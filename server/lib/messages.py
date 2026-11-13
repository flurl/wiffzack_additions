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
"""

from dataclasses import dataclass, field
import pathlib

MESSAGEDIR: pathlib.Path = pathlib.Path("./assets/messages")
MESSAGE_SUFFIXES: tuple[str, ...] = (".txt", ".html")


@dataclass
class Message:
    path: str
    name: str
    type: str
    content: str = ""
    # folder (category) the message is listed in, "" = message root
    folder: str = ""


@dataclass
class MessageFolder:
    path: str
    name: str


@dataclass
class MessageListing:
    path: str
    folders: list[MessageFolder] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)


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


def _listed_in(file: pathlib.Path) -> pathlib.Path:
    """The category folder in which ``file`` shows up in the listing."""
    parent: pathlib.Path = file.parent
    if parent != _root() and _is_message_folder(parent):
        return parent.parent
    return parent


def _to_message(file: pathlib.Path, content: str = "") -> Message:
    return Message(path=_rel(file), name=file.stem, type=file.suffix[1:].lower(),
                   content=content, folder=_rel(_listed_in(file)))


def list_folder(rel_path: str = "") -> MessageListing:
    """
    List the direct contents of a category folder (``""`` = message root).

    Raises FileNotFoundError if the folder does not exist, lies outside the
    message root or is a single-message folder.
    """
    folder: pathlib.Path = _resolve(rel_path)
    if not folder.is_dir() or (rel_path and _is_message_folder(folder)):
        raise FileNotFoundError(rel_path)

    listing: MessageListing = MessageListing(path=_rel(folder))
    for sub in _subfolders(folder):
        if _subfolders(sub):
            listing.folders.append(MessageFolder(path=_rel(sub), name=sub.name))
        elif files := _message_files(sub):
            listing.messages.append(_to_message(files[0]))
        # empty folders (or folders with only assets) are skipped

    listing.messages.extend(_to_message(f) for f in _message_files(folder))
    listing.messages.sort(key=lambda m: m.name.casefold())
    return listing


def get_message(rel_path: str) -> Message:
    """
    Return the message file at ``rel_path`` (relative to the message root)
    including its content.
    """
    file: pathlib.Path = _resolve(rel_path)
    if not file.is_file() or file.suffix.lower() not in MESSAGE_SUFFIXES:
        raise FileNotFoundError(rel_path)
    with open(file, "r", encoding="utf-8") as f:
        content: str = f.read()
    return _to_message(file, content)
