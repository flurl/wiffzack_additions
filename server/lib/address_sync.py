"""
Transfer the invoice address of an ``invoice_info`` message into Wiffzack (``adressen_basis``).

``invoice_info.json`` -> ``invoice_data.address``:
``{"wz_id": "47", "name", "first_name", "last_name", "street", "zip", "city"}``

- With a truthy ``wz_id`` the record with that ``adresse_id`` is updated (all fields are
  overwritten, empty/missing ones with ""). A missing record is an error.
- Without ``wz_id`` a new record is inserted.

The client first fetches a preview (:func:`plan_sync`), then confirms (:func:`execute_sync`).
Database writes only happen with ``[address_sync] write_enabled = true``; otherwise the
statements are only logged (dry-run). Afterwards a summary mail is sent to
``[address_sync] notify_recipients`` via the mail account the message came in with
(marked as test in dry-run mode). After a real write the transfer is stored in the
message's action state, so it can't be executed twice.
"""

from dataclasses import dataclass, field
from datetime import datetime
import logging
import threading
from typing import Any, cast

from lib import mail_import, messages
from wiffzack.db_repository import DatabaseRepository
from wiffzack.types import AddressValues, WriteResult

logger: logging.Logger = logging.getLogger("address_sync")

ACTION_TYPE: str = "invoice_info"
# key inside the invoice_info action state
STATE_KEY: str = "address_transfer"


@dataclass(frozen=True)
class AddressField:
    key: str       # key in the address object
    label: str     # German label for the summary mail
    max_len: int | None  # column length in adressen_basis (None = varchar(max))


# same order as AddressValues
FIELDS: tuple[AddressField, ...] = (
    AddressField("name", "Firma", None),
    AddressField("first_name", "Vorname", 50),
    AddressField("last_name", "Nachname", 50),
    AddressField("street", "Straße", 100),
    AddressField("zip", "PLZ", 10),
    AddressField("city", "Ort", 50),
)


@dataclass
class SyncError:
    # code for the client's translations, e.g. "not_found"; params for the message
    code: str
    params: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass
class FieldChange:
    field: str
    old: str | None  # None for an insert
    new: str


@dataclass
class SyncPlan:
    # "insert" | "update" | "none" (record already up to date) | "done" | "error"
    action: str
    wz_id: int | None = None
    changes: list[FieldChange] = field(default_factory=list[FieldChange])
    errors: list[SyncError] = field(default_factory=list[SyncError])
    # previous transfer (action "done")
    done: dict[str, Any] | None = None
    write_enabled: bool = False


@dataclass
class SyncResult:
    success: bool
    action: str
    wz_id: int | None
    # False in dry-run mode (nothing written)
    executed: bool
    changes: list[FieldChange] = field(default_factory=list[FieldChange])
    statements: list[str] = field(default_factory=list[str])
    errors: list[SyncError] = field(default_factory=list[SyncError])
    mail_sent: bool = False
    mail_error: str | None = None


# serializes executions, so two terminals can't insert the same address twice
_execute_lock: threading.Lock = threading.Lock()


def write_enabled(cfg: dict[str, Any]) -> bool:
    """Writes need an explicit ``write_enabled = true``."""
    return cfg.get("address_sync", {}).get("write_enabled") is True


def _invoice_info(rel_path: str) -> messages.MessageAction | None:
    message: messages.Message = messages.get_message(rel_path)
    return next((a for a in message.actions if a.type == ACTION_TYPE), None)


def _address(action: messages.MessageAction | None) -> dict[str, Any] | None:
    if action is None:
        return None
    data: Any = action.data
    if not isinstance(data, dict):
        return None
    invoice: Any = cast(dict[str, Any], data).get("invoice_data")
    if not isinstance(invoice, dict):
        return None
    address: Any = cast(dict[str, Any], invoice).get("address")
    return cast(dict[str, Any], address) if isinstance(address, dict) else None


def _values(address: dict[str, Any]) -> AddressValues:
    return AddressValues(*(str(address.get(f.key) or "").strip() for f in FIELDS))


def _validate(values: AddressValues) -> list[SyncError]:
    errors: list[SyncError] = []
    if not (values.firma or values.vorname or values.nachname):
        errors.append(SyncError("no_name"))
    for f, value in zip(FIELDS, values):
        if f.max_len is not None and len(value) > f.max_len:
            errors.append(SyncError("too_long", {"field": f.key, "max": f.max_len}))
    return errors


def _plan(repo: DatabaseRepository, rel_path: str,
          cfg: dict[str, Any]) -> tuple[SyncPlan, AddressValues | None]:
    enabled: bool = write_enabled(cfg)
    action: messages.MessageAction | None = _invoice_info(rel_path)
    address: dict[str, Any] | None = _address(action)
    if action is None or address is None:
        return SyncPlan("error", errors=[SyncError("no_address")], write_enabled=enabled), None

    done: Any = action.state.get(STATE_KEY)
    if isinstance(done, dict):
        done_state: dict[str, Any] = cast(dict[str, Any], done)
        return SyncPlan("done", wz_id=done_state.get("wz_id"), done=done_state,
                        write_enabled=enabled), None

    values: AddressValues = _values(address)
    errors: list[SyncError] = _validate(values)
    raw_id: Any = address.get("wz_id")
    if not raw_id:
        if errors:
            return SyncPlan("error", errors=errors, write_enabled=enabled), None
        changes: list[FieldChange] = [FieldChange(f.key, None, v) for f, v in zip(FIELDS, values)]
        return SyncPlan("insert", changes=changes, write_enabled=enabled), values

    try:
        wz_id = int(str(raw_id).strip())
    except ValueError:
        errors.insert(0, SyncError("invalid_wz_id", {"wz_id": str(raw_id)}))
        return SyncPlan("error", errors=errors, write_enabled=enabled), None
    current: AddressValues | None = repo.get_address(wz_id)
    if current is None:
        errors.insert(0, SyncError("not_found", {"wz_id": wz_id}))
    if errors or current is None:
        return SyncPlan("error", wz_id=wz_id, errors=errors, write_enabled=enabled), None
    changes = [FieldChange(f.key, old, new)
               for f, old, new in zip(FIELDS, current, values) if old != new]
    return SyncPlan("update" if changes else "none", wz_id=wz_id, changes=changes,
                    write_enabled=enabled), values


def plan_sync(repo: DatabaseRepository, rel_path: str, cfg: dict[str, Any]) -> SyncPlan:
    """What a transfer of the message's invoice address would do (reads only)."""
    return _plan(repo, rel_path, cfg)[0]


def execute_sync(repo: DatabaseRepository, rel_path: str, cfg: dict[str, Any]) -> SyncResult:
    """
    Insert or update the address (dry-run unless writes are enabled) and send the summary
    mail. The plan is recomputed here; the client's preview is not trusted.
    """
    with _execute_lock:
        plan, values = _plan(repo, rel_path, cfg)
        dry_run: bool = not plan.write_enabled
        if plan.action in ("done", "none"):
            return SyncResult(success=True, action=plan.action, wz_id=plan.wz_id,
                              executed=False)
        if plan.action == "error" or values is None:
            result: SyncResult = SyncResult(success=False, action="error", wz_id=plan.wz_id,
                                            executed=False, errors=plan.errors)
            _notify(cfg, rel_path, result)
            return result

        try:
            write: WriteResult
            if plan.action == "insert":
                write = repo.insert_address(values, dry_run=dry_run)
                wz_id: int | None = write.new_id
            else:
                assert plan.wz_id is not None
                write = repo.update_address(plan.wz_id, values, dry_run=dry_run)
                wz_id = plan.wz_id
        except Exception as e:
            logger.error(f"Address transfer for {rel_path} failed", exc_info=True)
            result = SyncResult(success=False, action=plan.action, wz_id=plan.wz_id,
                                executed=False, changes=plan.changes,
                                errors=[SyncError("db_error", {"error": str(e)})])
            _notify(cfg, rel_path, result)
            return result

        result = SyncResult(success=True, action=plan.action, wz_id=wz_id,
                            executed=write.executed, changes=plan.changes,
                            statements=write.statements)
        if write.executed:
            _remember(rel_path, result)
        logger.info(f"Address transfer for {rel_path}: {plan.action} wz_id={wz_id} "
                    f"({'executed' if write.executed else 'DRY-RUN'})")
        _notify(cfg, rel_path, result)
        return result


def _remember(rel_path: str, result: SyncResult) -> None:
    action: messages.MessageAction | None = _invoice_info(rel_path)
    state: dict[str, Any] = dict(action.state) if action else {}
    state[STATE_KEY] = {"action": result.action, "wz_id": result.wz_id,
                        "at": datetime.now().isoformat(timespec="seconds")}
    messages.set_action_state(rel_path, ACTION_TYPE, state)


# region Summary mail

_ERROR_TEXTS: dict[str, str] = {
    "no_address": "Die Rechnungsinfo enthält keine Adresse.",
    "no_name": "Firma, Vorname oder Nachname muss angegeben sein.",
    "too_long": "{field} ist zu lang (max. {max} Zeichen).",
    "invalid_wz_id": "Ungültige wz_id: {wz_id}",
    "not_found": "Es gibt keine Adresse mit wz_id {wz_id} in Wiffzack.",
    "db_error": "Datenbankfehler: {error}",
}


def _label(key: str) -> str:
    return next((f.label for f in FIELDS if f.key == key), key)


def _error_text(error: SyncError) -> str:
    params: dict[str, Any] = dict(error.params)
    if "field" in params:
        params["field"] = _label(str(params["field"]))
    return _ERROR_TEXTS.get(error.code, error.code).format(**params)


def build_mail(rel_path: str, result: SyncResult, data: dict[str, Any],
               meta: dict[str, Any]) -> tuple[str, str]:
    """Subject and plain text body of the summary mail."""
    test: bool = result.success and not result.executed
    prefix: str = "[TESTMODUS] " if test else ""
    wz_text: str = (str(result.wz_id) if result.wz_id is not None
                    else "(wird erst beim echten Anlegen vergeben)")
    address: dict[str, Any] = _address(messages.MessageAction(ACTION_TYPE, data)) or {}
    name: str = (str(address.get("name") or "").strip()
                 or " ".join(str(address.get(k) or "") for k in ("first_name", "last_name")).strip()
                 or "?")

    if not result.success:
        subject: str = f"FEHLER bei Wiffzack-Adresse: wz_id {wz_text} – {name}"
        what: str = "Die Adresse konnte NICHT übernommen werden."
    elif result.action == "insert":
        subject = f"{prefix}Wiffzack-Adresse angelegt: wz_id {wz_text} – {name}"
        what = "Neue Adresse angelegt."
    else:
        subject = f"{prefix}Wiffzack-Adresse aktualisiert: wz_id {wz_text} – {name}"
        what = "Bestehende Adresse aktualisiert."

    lines: list[str] = []
    if test:
        lines += ["*** TESTMODUS: Es wurde nichts in die Datenbank geschrieben. ***",
                  "*** Schreibzugriffe aktivieren: [address_sync] write_enabled = true ***", ""]
    lines += [what, "", f"wz_id: {wz_text}", ""]
    if result.errors:
        lines += ["Fehler:"] + [f"  - {_error_text(e)}" for e in result.errors] + [""]
    if result.changes:
        lines.append("Neue Werte:" if result.action == "insert" else "Änderungen:")
        for change in result.changes:
            if change.old is None:
                lines.append(f"  {_label(change.field)}: \"{change.new}\"")
            else:
                lines.append(f"  {_label(change.field)}: \"{change.old}\" -> \"{change.new}\"")
        lines.append("")
    when: str = ", ".join(str(data.get(k)) for k in ("date", "time") if data.get(k))
    lines += ["Veranstaltung: " + " – ".join(p for p in (str(data.get("event") or ""), when) if p),
              f"Nachricht: {rel_path}"]
    if meta.get("from"):
        lines.append(f"Mail von: {meta['from']}")
    if result.statements:
        lines += ["", "Würde ausführen:" if test else "Ausgeführt:"]
        lines += [f"  {s}" for s in result.statements]
    return subject, "\n".join(lines) + "\n"


def _notify(cfg: dict[str, Any], rel_path: str, result: SyncResult) -> None:
    """Send the summary mail; problems are recorded in the result, never raised."""
    recipients: list[str] = list(cfg.get("address_sync", {}).get("notify_recipients", []))
    if not recipients:
        result.mail_error = "no_recipients"
        logger.warning("Address transfer: no [address_sync] notify_recipients configured")
        return
    try:
        meta: dict[str, Any] = messages.get_meta(rel_path)
        account: mail_import.MailAccount | None = mail_import.find_account(
            cfg, str(meta.get("account") or ""))
        if account is None:
            result.mail_error = "no_account"
            logger.warning(f"Address transfer: no mail account to send from for {rel_path}")
            return
        action: messages.MessageAction | None = _invoice_info(rel_path)
        action_data: Any = action.data if action else None
        data: dict[str, Any] = (cast(dict[str, Any], action_data)
                                if isinstance(action_data, dict) else {})
        subject, body = build_mail(rel_path, result, data, meta)
        mail_import.send_mail(account, recipients, subject, body)
        result.mail_sent = True
    except Exception as e:
        result.mail_error = str(e)
        logger.error(f"Address transfer: sending the summary mail for {rel_path} failed",
                     exc_info=True)

# endregion
