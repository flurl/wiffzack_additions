"""
Import messages from IMAP mail accounts (config section ``[mail]``).

Every mail in an account's inbox is processed:

- Subject ``PIN [YYYY-MM-DD] SUBJECT`` (PIN must match): the body is saved as a new
  message in the account's folder below the message root, the mail is flagged as read
  and moved to the ``processed`` IMAP folder. With a date, the message is only shown on
  that day and the day after and deleted afterwards.
- Anything else is flagged as read and moved to the ``ignored`` IMAP folder.

Attachments named ``<action type>.json`` (see ``messages.ACTION_TYPES``) are saved with the
message and become actions in the message view.

Runs as a daemon thread inside the server process (see ``start_background_import``);
``python -m lib.mail_import --once`` (from ``server/``) runs a single poll.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import imaplib
import json
import logging
import re
import smtplib
import ssl
import threading
from typing import Any, Iterator, cast

from lib import messages

logger: logging.Logger = logging.getLogger("mail_import")

IMAP_TIMEOUT_SECS: int = 30
DEFAULT_POLL_INTERVAL_SECS: int = 60
_DATE_TOKEN: re.Pattern[str] = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:\s+(.*))?$", re.DOTALL)


@dataclass
class MailAccount:
    address: str
    server: str
    port: int
    ssl: bool
    username: str
    password: str
    pin: str
    inbox: str = "INBOX"
    processed_folder: str = "processed"
    ignored_folder: str = "ignored"
    # explicit message folder name, overrides the automatic naming
    folder: str | None = None
    # SMTP for sending notifications with this account (same username/password)
    smtp_server: str = ""
    smtp_port: int = 465
    smtp_ssl: bool = True


@dataclass
class ParsedSubject:
    name: str
    # date of a date-bound message (shown on that day and the day after)
    valid_on: date | None = None


# region Config

def load_accounts(cfg: dict[str, Any]) -> list[MailAccount]:
    """Build the accounts from ``cfg["mail"]``; per-account values override global ones."""
    mail_cfg: dict[str, Any] = cfg.get("mail", {})
    accounts: list[MailAccount] = []
    for acc in mail_cfg.get("accounts", []):
        try:
            use_ssl: bool = bool(acc.get("ssl", True))
            address: str = acc["address"]
            accounts.append(MailAccount(
                address=address,
                server=acc["server"],
                port=int(acc.get("port", 993 if use_ssl else 143)),
                ssl=use_ssl,
                username=acc.get("username", address),
                password=acc["password"],
                pin=str(acc.get("pin", mail_cfg.get("pin", ""))),
                inbox=acc.get("inbox", "INBOX"),
                processed_folder=acc.get(
                    "processed_folder", mail_cfg.get("processed_folder", "processed")),
                ignored_folder=acc.get(
                    "ignored_folder", mail_cfg.get("ignored_folder", "ignored")),
                folder=acc.get("folder"),
                smtp_server=acc.get("smtp_server", acc["server"]),
                smtp_port=int(acc.get("smtp_port",
                                      465 if acc.get("smtp_ssl", True) else 587)),
                smtp_ssl=bool(acc.get("smtp_ssl", True)),
            ))
        except KeyError as e:
            logger.error(f"Mail account {acc.get('address', '?')} is missing config key {e}")
    return accounts


def account_folder_names(accounts: list[MailAccount]) -> dict[str, str]:
    """
    Message folder name per account address.

    The local part of the address is used (``1st_floor@example.org`` -> ``1st_floor``).
    If several accounts share a local part, all of them use their full address instead,
    so the names don't depend on the config order. An explicit ``folder`` always wins.
    Accounts whose name still clashes with an earlier one are left out (and logged).
    """
    local_counts: dict[str, int] = {}
    for acc in accounts:
        local: str = acc.address.split("@")[0].casefold()
        local_counts[local] = local_counts.get(local, 0) + 1

    names: dict[str, str] = {}
    taken: set[str] = set()
    for acc in accounts:
        local_part: str = acc.address.split("@")[0]
        if acc.folder:
            raw: str = acc.folder
        elif local_counts[local_part.casefold()] > 1:
            raw = acc.address
        else:
            raw = local_part
        name: str = messages.sanitize_name(raw, fallback=messages.sanitize_name(acc.address))
        if name.casefold() in taken:
            logger.error(f"Message folder name '{name}' of mail account {acc.address} clashes "
                         f"with another account; skipping it. Set 'folder' in its config.")
            continue
        taken.add(name.casefold())
        names[acc.address] = name
    return names

# endregion


# region Mail parsing

def parse_subject(subject: str, pin: str) -> ParsedSubject | None:
    """
    Parse ``PIN [YYYY-MM-DD] SUBJECT``. Returns None if the PIN doesn't match exactly or
    the date is invalid. An empty subject falls back to the date or "Nachricht".
    """
    if not pin:
        return None
    parts: list[str] = subject.strip().split(maxsplit=1)
    if not parts or parts[0] != pin:
        return None
    rest: str = parts[1] if len(parts) > 1 else ""
    msg_date: date | None = None
    if match := _DATE_TOKEN.match(rest):
        try:
            msg_date = date.fromisoformat(match.group(1))
        except ValueError:
            return None
        rest = match.group(2) or ""
    name: str = rest.strip() or (msg_date.isoformat() if msg_date else "Nachricht")
    return ParsedSubject(name=name, valid_on=msg_date)


class _HTMLToText(HTMLParser):
    _BLOCK_TAGS: frozenset[str] = frozenset({
        "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
        "table", "ul", "ol", "blockquote", "pre", "hr"})
    _SKIP_TAGS: frozenset[str] = frozenset({"script", "style", "head", "title"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._parts.append(data)

    def text(self) -> str:
        lines: list[str] = [" ".join(line.split()) for line in "".join(self._parts).splitlines()]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_to_text(html: str) -> str:
    parser: _HTMLToText = _HTMLToText()
    parser.feed(html)
    parser.close()
    return parser.text()


def extract_body(msg: EmailMessage) -> str:
    """The plain text body; HTML-only mails are converted to text."""
    part: EmailMessage | None = msg.get_body(preferencelist=("plain", "html"))  # type: ignore[assignment]
    if part is None:
        return ""
    content: str = part.get_content()
    if part.get_content_subtype() == "html":
        return html_to_text(content)
    return content.strip()


def iter_action_attachments(msg: EmailMessage) -> Iterator[tuple[str, bytes]]:
    """Yield ``(<type>.json, data)`` for valid JSON attachments of known action types."""
    wanted: dict[str, str] = {f"{t}.json": t for t in messages.ACTION_TYPES}
    for part in msg.iter_attachments():
        filename: str | None = part.get_filename()
        if not filename or filename.casefold() not in wanted:
            continue
        payload: Any = part.get_payload(decode=True) or b""
        try:
            data: Any = json.loads(payload)
        except ValueError:
            logger.warning(f"Ignoring attachment {filename}: invalid JSON")
            continue
        yield (f"{wanted[filename.casefold()]}.json",
               json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def _received(msg: EmailMessage) -> datetime:
    try:
        return parsedate_to_datetime(str(msg["Date"]))
    except (TypeError, ValueError):
        return datetime.now()


def import_mail(msg: EmailMessage, account: MailAccount, folder_name: str) -> bool:
    """
    Save the mail as a message if its subject carries the PIN.
    Returns False if the mail is to be ignored. Mails already imported (same Message-ID)
    count as imported without being saved again.
    """
    parsed: ParsedSubject | None = parse_subject(str(msg.get("Subject", "")), account.pin)
    if parsed is None:
        return False
    message_id: str = str(msg.get("Message-ID", "")).strip()
    if message_id and messages.find_by_message_id(folder_name, message_id):
        logger.info(f"Mail {message_id} of {account.address} already imported")
        return True
    meta: dict[str, Any] = {
        "source": "mail",
        "account": account.address,
        "message_id": message_id,
        "from": str(msg.get("From", "")),
        "received": _received(msg).isoformat(),
        "valid_from": parsed.valid_on.isoformat() if parsed.valid_on else None,
        "valid_until": ((parsed.valid_on + timedelta(days=1)).isoformat()
                        if parsed.valid_on else None),
    }
    path: str = messages.create_message(folder_name, parsed.name, extract_body(msg), meta,
                                        dict(iter_action_attachments(msg)))
    logger.info(f"Imported mail from {meta['from']} of {account.address} as {path}")
    return True

# endregion


# region SMTP

def find_account(cfg: dict[str, Any], address: str) -> MailAccount | None:
    """The configured account with this address (case-insensitive)."""
    return next((acc for acc in load_accounts(cfg)
                 if acc.address.casefold() == address.casefold()), None)


def send_mail(account: MailAccount, recipients: list[str], subject: str, body: str) -> None:
    """Send a plain text mail from ``account`` via its SMTP server."""
    msg: EmailMessage = EmailMessage()
    msg["From"] = account.address
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(body)
    context: ssl.SSLContext = ssl.create_default_context()
    smtp: smtplib.SMTP
    if account.smtp_ssl:
        smtp = smtplib.SMTP_SSL(account.smtp_server, account.smtp_port,
                                timeout=IMAP_TIMEOUT_SECS, context=context)
    else:
        smtp = smtplib.SMTP(account.smtp_server, account.smtp_port, timeout=IMAP_TIMEOUT_SECS)
        smtp.starttls(context=context)
    with smtp:
        smtp.login(account.username, account.password)
        smtp.send_message(msg)
    logger.info(f"Sent mail '{subject}' from {account.address} to {', '.join(recipients)}")

# endregion


# region IMAP

def _quote(mailbox: str) -> str:
    return '"' + mailbox.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _connect(account: MailAccount) -> imaplib.IMAP4:
    imap: imaplib.IMAP4
    if account.ssl:
        imap = imaplib.IMAP4_SSL(account.server, account.port, timeout=IMAP_TIMEOUT_SECS)
    else:
        imap = imaplib.IMAP4(account.server, account.port, timeout=IMAP_TIMEOUT_SECS)
        imap.starttls(ssl.create_default_context())
    imap.login(account.username, account.password)
    return imap


def _capabilities(imap: imaplib.IMAP4) -> set[str]:
    typ, data = imap.capability()
    if typ != "OK" or not data or not data[0]:
        return set()
    raw: bytes | str = data[0]
    text: str = raw.decode() if isinstance(raw, bytes) else raw
    return {c.upper() for c in text.split()}


def _ensure_mailbox(imap: imaplib.IMAP4, mailbox: str) -> None:
    # fails if it already exists, which is fine
    typ, _ = imap.create(_quote(mailbox))
    if typ == "OK":
        logger.info(f"Created IMAP folder {mailbox}")


def _move(imap: imaplib.IMAP4, uid: str, mailbox: str, caps: set[str]) -> None:
    imap.uid("STORE", uid, "+FLAGS", "(\\Seen)")
    if "MOVE" in caps:
        typ, data = imap.uid("MOVE", uid, _quote(mailbox))
        if typ != "OK":
            raise imaplib.IMAP4.error(f"MOVE to {mailbox} failed: {data}")
        return
    typ, data = imap.uid("COPY", uid, _quote(mailbox))
    if typ != "OK":
        raise imaplib.IMAP4.error(f"COPY to {mailbox} failed: {data}")
    imap.uid("STORE", uid, "+FLAGS", "(\\Deleted)")
    if "UIDPLUS" in caps:
        imap.uid("EXPUNGE", uid)
    else:
        imap.expunge()


def _fetch(imap: imaplib.IMAP4, uid: str) -> EmailMessage:
    typ, data = imap.uid("FETCH", uid, "(BODY.PEEK[])")
    if typ != "OK":
        raise imaplib.IMAP4.error(f"FETCH {uid} failed: {data}")
    for item in data:
        if isinstance(item, tuple):
            # imaplib responses are untyped; message parts are (b"<header>", b"<raw mail>")
            raw_mail: bytes = cast(bytes, item[1])
            return BytesParser(EmailMessage, policy=policy.default).parsebytes(raw_mail)
    raise imaplib.IMAP4.error(f"FETCH {uid} returned no message")


def process_account(account: MailAccount, folder_name: str) -> None:
    """Import or ignore every mail in the account's inbox."""
    imap: imaplib.IMAP4 = _connect(account)
    try:
        caps: set[str] = _capabilities(imap)
        _ensure_mailbox(imap, account.processed_folder)
        _ensure_mailbox(imap, account.ignored_folder)
        typ, data = imap.select(_quote(account.inbox))
        if typ != "OK":
            raise imaplib.IMAP4.error(f"Cannot select {account.inbox}: {data}")
        typ, data = imap.uid("SEARCH", None, "ALL")  # type: ignore[arg-type]
        uids: list[str] = data[0].decode().split() if typ == "OK" and data and data[0] else []
        for uid in uids:
            target: str = account.ignored_folder
            try:
                msg: EmailMessage = _fetch(imap, uid)
                if import_mail(msg, account, folder_name):
                    target = account.processed_folder
                else:
                    logger.info(f"Ignoring mail '{msg.get('Subject', '')}' of {account.address}")
            except Exception:
                # move it away anyway so it doesn't fail on every poll;
                # it can be recovered from the ignored IMAP folder
                logger.error(f"Failed to import mail {uid} of {account.address}",
                             exc_info=True)
            _move(imap, uid, target, caps)
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def poll_once(cfg: dict[str, Any]) -> None:
    """Delete expired messages, then process all configured accounts."""
    try:
        messages.delete_expired()
    except Exception:
        logger.error("Failed to delete expired messages", exc_info=True)
    accounts: list[MailAccount] = load_accounts(cfg)
    folder_names: dict[str, str] = account_folder_names(accounts)
    for account in accounts:
        folder_name: str | None = folder_names.get(account.address)
        if folder_name is None:
            continue
        try:
            process_account(account, folder_name)
        except Exception:
            logger.error(f"Mail import for {account.address} failed", exc_info=True)


def _run_forever(cfg: dict[str, Any], interval: float, stop: threading.Event) -> None:
    while True:
        try:
            poll_once(cfg)
        except Exception:
            logger.error("Mail import poll failed", exc_info=True)
        if stop.wait(interval):
            return


def start_background_import(cfg: dict[str, Any],
                            stop: threading.Event | None = None) -> threading.Thread | None:
    """Start polling in a daemon thread. Returns None if the import is disabled."""
    mail_cfg: dict[str, Any] = cfg.get("mail", {})
    if not mail_cfg.get("enabled", False):
        logger.info("Mail import disabled")
        return None
    if not mail_cfg.get("accounts"):
        logger.warning("Mail import enabled, but no accounts configured")
        return None
    interval: float = float(mail_cfg.get("poll_interval_secs", DEFAULT_POLL_INTERVAL_SECS))
    thread: threading.Thread = threading.Thread(
        target=_run_forever, args=(cfg, interval, stop or threading.Event()),
        name="mail_import", daemon=True)
    thread.start()
    logger.info(f"Mail import started (every {interval:g}s)")
    return thread

# endregion


if __name__ == "__main__":
    import argparse
    import logging.config
    from lib.config import ConfigLoader

    arg_parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("--once", action="store_true", help="run a single poll and exit")
    args: argparse.Namespace = arg_parser.parse_args()
    logging.config.fileConfig("logging.conf", disable_existing_loggers=False)
    loaded_cfg: dict[str, Any] = ConfigLoader().config
    if args.once:
        poll_once(loaded_cfg)
    else:
        if start_background_import(loaded_cfg) is not None:
            threading.Event().wait()
