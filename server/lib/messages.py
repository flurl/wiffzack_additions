"""
File-based messages shown on the terminals.

Layout below ``MESSAGEDIR`` (see ``assets/messages/README.md``):

- A folder **without subfolders** that contains message files is a *single message*.
  Its first message file (sorted by name) is the message; other files are assets
  (images, scripts, ...) for HTML messages.
- A folder **with subfolders** is a *category*. It is listed as a folder in the UI.
  Message files lying directly in a category are listed as messages, too.

Messages and folders are identified by their path relative to ``MESSAGEDIR``
(POSIX separators), e.g. ``schulungen/kassa/Kassa.txt`` or ``schulungen/kassa``.

A single-message folder may additionally contain

- ``.message.json`` (hidden metadata, e.g. written by the mail import). Its
  ``valid_from``/``valid_until`` dates (ISO, inclusive) restrict when the message is shown;
  expired messages are removed by :func:`delete_expired`.
- ``<action type>.json`` files for the types in :data:`ACTION_TYPES`. Each one adds an
  action (button) to the message view; the JSON content is passed to the action.
  Results of an action can be persisted in the metadata (see :func:`set_action_state`).
"""

from dataclasses import dataclass, field
from datetime import date
import json
import logging
import os
import pathlib
import re
import shutil
import unicodedata
import uuid
from typing import Any, cast

logger: logging.Logger = logging.getLogger(__name__)

MESSAGEDIR: pathlib.Path = pathlib.Path("./assets/messages")
MESSAGE_SUFFIXES: tuple[str, ...] = (".txt", ".html")
META_FILENAME: str = ".message.json"
ACTION_STATE_KEY: str = "action_state"
# known action types; an attached/placed "<type>.json" triggers the action.
# New actions also need an entry in client/src/messageActions.js
ACTION_TYPES: frozenset[str] = frozenset({"invoice_info"})

_INVALID_NAME_CHARS: re.Pattern[str] = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WINDOWS_RESERVED: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)})


@dataclass
class MessageAction:
    type: str
    data: Any
    # persisted state of the action (".message.json" -> "action_state" -> type), e.g. results
    state: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass
class Message:
    path: str
    name: str
    type: str
    content: str = ""
    # folder (category) the message is listed in, "" = message root
    folder: str = ""
    actions: list[MessageAction] = field(default_factory=list[MessageAction])
    # validity range of date-bound messages (ISO dates, inclusive), None = unrestricted
    valid_from: str | None = None
    valid_until: str | None = None


@dataclass
class MessageFolder:
    path: str
    name: str


@dataclass
class MessageListing:
    path: str
    folders: list[MessageFolder] = field(default_factory=list[MessageFolder])
    messages: list[Message] = field(default_factory=list[Message])


def _sort_key(entry: pathlib.Path) -> str:
    return entry.name.casefold()


def _visible_entries(folder: pathlib.Path) -> list[pathlib.Path]:
    return sorted((e for e in folder.iterdir() if not e.name.startswith(".")), key=_sort_key)


def _subfolders(folder: pathlib.Path) -> list[pathlib.Path]:
    return [e for e in _visible_entries(folder) if e.is_dir()]


def _message_files(folder: pathlib.Path) -> list[pathlib.Path]:
    return [e for e in _visible_entries(folder)
            if e.is_file() and e.suffix.lower() in MESSAGE_SUFFIXES]


def _is_message_folder(folder: pathlib.Path) -> bool:
    return not _subfolders(folder) and bool(_message_files(folder))


def _root() -> pathlib.Path:
    return MESSAGEDIR.resolve()


def _resolve(rel_path: str) -> pathlib.Path:
    """Resolve ``rel_path`` below the message root; reject anything escaping it."""
    root: pathlib.Path = _root()
    target: pathlib.Path = (root / rel_path).resolve()
    if not target.is_relative_to(root):
        raise FileNotFoundError(rel_path)
    return target


def _rel(path: pathlib.Path) -> str:
    rel: str = path.relative_to(_root()).as_posix()
    return "" if rel == "." else rel


def _owns_folder(file: pathlib.Path) -> bool:
    """True if ``file`` is the message of a single-message folder (not a loose file)."""
    parent: pathlib.Path = file.parent
    return parent != _root() and _is_message_folder(parent)


def _listed_in(file: pathlib.Path) -> pathlib.Path:
    """The category folder in which ``file`` shows up in the listing."""
    return file.parent.parent if _owns_folder(file) else file.parent


def _to_message(file: pathlib.Path, content: str = "") -> Message:
    message: Message = Message(path=_rel(file), name=file.stem, type=file.suffix[1:].lower(),
                               content=content, folder=_rel(_listed_in(file)))
    if _owns_folder(file):
        meta: dict[str, Any] = _read_meta(file.parent)
        valid_from: date | None = _meta_date(meta, "valid_from")
        valid_until: date | None = _meta_date(meta, "valid_until")
        message.valid_from = valid_from.isoformat() if valid_from else None
        message.valid_until = valid_until.isoformat() if valid_until else None
    return message


def _read_meta(folder: pathlib.Path) -> dict[str, Any]:
    meta_file: pathlib.Path = folder / META_FILENAME
    if not meta_file.is_file():
        return {}
    try:
        with open(meta_file, "r", encoding="utf-8") as f:
            meta: Any = json.load(f)
    except (OSError, ValueError):
        logger.warning(f"Unreadable message metadata: {meta_file}", exc_info=True)
        return {}
    # JSON object keys are always strings
    return cast(dict[str, Any], meta) if isinstance(meta, dict) else {}


def _meta_date(meta: dict[str, Any], key: str) -> date | None:
    value: Any = meta.get(key)
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        logger.warning(f"Invalid {key} in message metadata: {value!r}")
        return None


def _is_visible(msg_folder: pathlib.Path, today: date) -> bool:
    """Whether the single-message folder is shown on ``today`` (inclusive date range)."""
    meta: dict[str, Any] = _read_meta(msg_folder)
    valid_from: date | None = _meta_date(meta, "valid_from")
    valid_until: date | None = _meta_date(meta, "valid_until")
    if valid_from is not None and today < valid_from:
        return False
    if valid_until is not None and today > valid_until:
        return False
    return True


def _write_meta(folder: pathlib.Path, meta: dict[str, Any]) -> None:
    """Write the metadata atomically (temp file + replace)."""
    tmp_file: pathlib.Path = folder / f"{META_FILENAME}.tmp"
    tmp_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_file, folder / META_FILENAME)


def _action_states(meta: dict[str, Any]) -> dict[str, Any]:
    states: Any = meta.get(ACTION_STATE_KEY)
    return cast(dict[str, Any], states) if isinstance(states, dict) else {}


def _read_actions(msg_folder: pathlib.Path) -> list[MessageAction]:
    states: dict[str, Any] = _action_states(_read_meta(msg_folder))
    actions: list[MessageAction] = []
    for action_type in sorted(ACTION_TYPES):
        action_file: pathlib.Path = msg_folder / f"{action_type}.json"
        if not action_file.is_file():
            continue
        try:
            with open(action_file, "r", encoding="utf-8") as f:
                data: Any = json.load(f)
            state: Any = states.get(action_type)
            actions.append(MessageAction(
                type=action_type, data=data,
                state=cast(dict[str, Any], state) if isinstance(state, dict) else {}))
        except (OSError, ValueError):
            logger.warning(f"Skipping unreadable action file {action_file}", exc_info=True)
    return actions


def list_folder(rel_path: str = "", today: date | None = None) -> MessageListing:
    """
    List the direct contents of a category folder (``""`` = message root).
    Date-bound messages outside their validity range (relative to ``today``) are hidden.

    Raises FileNotFoundError if the folder does not exist, lies outside the
    message root or is a single-message folder.
    """
    today = today or date.today()
    folder: pathlib.Path = _resolve(rel_path)
    if not folder.is_dir() or (rel_path and _is_message_folder(folder)):
        raise FileNotFoundError(rel_path)

    listing: MessageListing = MessageListing(path=_rel(folder))
    for sub in _subfolders(folder):
        if _subfolders(sub):
            listing.folders.append(MessageFolder(path=_rel(sub), name=sub.name))
        elif (files := _message_files(sub)) and _is_visible(sub, today):
            listing.messages.append(_to_message(files[0]))
        # empty folders (or folders with only assets) are skipped

    listing.messages.extend(_to_message(f) for f in _message_files(folder))
    listing.messages.sort(key=lambda m: m.name.casefold())
    return listing


def get_message(rel_path: str, today: date | None = None) -> Message:
    """
    Return the message file at ``rel_path`` (relative to the message root)
    including its content and actions.

    Raises FileNotFoundError if it does not exist or is not shown on ``today``.
    """
    today = today or date.today()
    file: pathlib.Path = _resolve(rel_path)
    if not file.is_file() or file.suffix.lower() not in MESSAGE_SUFFIXES:
        raise FileNotFoundError(rel_path)
    owns_folder: bool = _owns_folder(file)
    if owns_folder and not _is_visible(file.parent, today):
        raise FileNotFoundError(rel_path)
    with open(file, "r", encoding="utf-8") as f:
        content: str = f.read()
    message: Message = _to_message(file, content)
    if owns_folder:
        message.actions = _read_actions(file.parent)
    return message


def get_meta(rel_path: str) -> dict[str, Any]:
    """Metadata of the message ``rel_path`` ({} for loose files or without metadata)."""
    file: pathlib.Path = _resolve(rel_path)
    if not file.is_file():
        raise FileNotFoundError(rel_path)
    return _read_meta(file.parent) if _owns_folder(file) else {}


def set_action_state(rel_path: str, action_type: str, state: dict[str, Any]) -> None:
    """
    Persist ``state`` for an action of the message ``rel_path`` (a message file that has its
    own message folder) in its metadata, replacing the previous state of that action.
    """
    file: pathlib.Path = _resolve(rel_path)
    if not file.is_file() or not _owns_folder(file):
        raise FileNotFoundError(rel_path)
    meta: dict[str, Any] = _read_meta(file.parent)
    states: dict[str, Any] = _action_states(meta)
    states[action_type] = state
    meta[ACTION_STATE_KEY] = states
    _write_meta(file.parent, meta)


def sanitize_name(text: str, fallback: str = "Nachricht", max_len: int = 80) -> str:
    """Turn arbitrary text into a safe file/folder name (Windows rules, not hidden)."""
    name: str = unicodedata.normalize("NFC", text)
    # whitespace (tabs, folded header newlines) first, so it becomes spaces rather than "_"
    name = " ".join(name.split())
    name = _INVALID_NAME_CHARS.sub("_", name)
    name = name[:max_len].strip(" .")
    if not name:
        return fallback
    if name.split(".")[0].upper() in _WINDOWS_RESERVED:
        name = f"_{name}"
    return name


def _unique_name(parent: pathlib.Path, name: str) -> str:
    """``name`` or ``name (2)``, ``name (3)``, ... not yet used in ``parent`` (case-insensitive)."""
    taken: set[str] = {e.name.casefold() for e in parent.iterdir()} if parent.is_dir() else set()
    candidate: str = name
    counter = 2
    while candidate.casefold() in taken:
        candidate = f"{name} ({counter})"
        counter += 1
    return candidate


def create_message(parent_rel: str, name: str, content: str,
                   meta: dict[str, Any] | None = None,
                   attachments: dict[str, bytes] | None = None) -> str:
    """
    Create a single-message folder ``<parent_rel>/<name>/`` with ``<name>.txt``,
    the metadata file and ``attachments`` (file name -> bytes).
    ``name`` is sanitized and made unique. The folder is written under a hidden temporary
    name and renamed at the end, so a half-written message is never listed.

    Returns the path of the message file relative to the message root.
    """
    parent: pathlib.Path = _resolve(parent_rel)
    parent.mkdir(parents=True, exist_ok=True)
    safe_name: str = sanitize_name(name)
    tmp_folder: pathlib.Path = parent / f".tmp-{uuid.uuid4().hex}"
    tmp_folder.mkdir()
    try:
        (tmp_folder / f"{safe_name}.txt").write_text(content, encoding="utf-8")
        if meta is not None:
            (tmp_folder / META_FILENAME).write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        for file_name, data in (attachments or {}).items():
            (tmp_folder / sanitize_name(file_name)).write_bytes(data)
        target: pathlib.Path = parent / _unique_name(parent, safe_name)
        tmp_folder.rename(target)
    except BaseException:
        shutil.rmtree(tmp_folder, ignore_errors=True)
        raise
    return _rel(target / f"{safe_name}.txt")


def find_by_message_id(parent_rel: str, message_id: str) -> bool:
    """Whether a message folder directly below ``parent_rel`` has this mail Message-ID."""
    if not message_id:
        return False
    try:
        parent: pathlib.Path = _resolve(parent_rel)
    except FileNotFoundError:
        return False
    if not parent.is_dir():
        return False
    return any(_read_meta(sub).get("message_id") == message_id
               for sub in parent.iterdir() if sub.is_dir())


def delete_expired(today: date | None = None) -> int:
    """
    Delete all single-message folders whose ``valid_until`` lies before ``today``.
    Returns the number of deleted messages.
    """
    today = today or date.today()
    root: pathlib.Path = _root()
    if not root.is_dir():
        return 0
    deleted = 0
    for meta_file in list(root.rglob(META_FILENAME)):
        folder: pathlib.Path = meta_file.parent
        valid_until: date | None = _meta_date(_read_meta(folder), "valid_until")
        if (valid_until is None or valid_until >= today or folder == root
                or not folder.resolve().is_relative_to(root) or _subfolders(folder)):
            continue
        logger.info(f"Deleting expired message {_rel(folder)} (valid until {valid_until})")
        shutil.rmtree(folder)
        deleted += 1
    return deleted
