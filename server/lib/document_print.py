"""
Print arbitrary documents on the ESC/POS receipt printers.

A *document* is a ``step`` HTML template plus a function that builds the template namespace
from request parameters. :func:`print_document` renders it, converts it to ESC/POS by
:class:`EscPosHTMLParser` and writes it to the spool folder of a terminal
(``SPOOLDIR/<terminal>/``), the same folders invoices are spooled to.

There are two kinds of documents, printed the same way:

- *Registered documents* (:data:`DOCUMENTS`): template in ``PRINTTEMPLATESPATH`` and code
  that loads their data from parameters (e.g. ``invoice_info`` reads a message).
- *Template documents*: every ``*.html`` in ``PRINTTEMPLATESPATH/documents/``, no code and
  no parameters. :func:`list_template_documents` lists them (the menu button's
  "Zum Drucken" menu). ``Testdruck.html`` shows what the printer can do.
  A registered document wins over a template document of the same name.

Templates are expanded with ``escape=True`` (``{{x}}`` is HTML-escaped, ``{{!x}}`` is raw)
and ``strip=False`` (keeps runs of spaces, which fixed-width columns rely on). Keep text
tightly inside tags (``<p>...</p>``): whitespace-only text between tags is not printed.

Available in every template: the helpers ``columns(left, right)``, ``money(value)``,
``vertical_table(labels, ...)``, ``LINE_WIDTH`` and the values ``terminal``, ``now``, ``date``, ``time`` (print time; a
document's own values of the same name take precedence, e.g. ``invoice_info``'s event date).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import html
import logging
from pathlib import Path
import re
import textwrap
import unicodedata
from typing import Any, LiteralString, cast

import step

from lib.EscPos.EscPosHTMLParser import EscPosHTMLParser
import lib.messages as messages

logger: logging.Logger = logging.getLogger(__name__)

PRINTERPROFILE: LiteralString = "TM-T88II"
SPOOLDIR: Path = Path("./spool")
PRINTTEMPLATESPATH: Path = Path("./print_templates/")
# characters per line in font b on the TM-T88II
LINE_WIDTH: int = 56

# subfolder of PRINTTEMPLATESPATH with the template documents
DOCUMENTS_FOLDER: str = "documents"

_NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_-]+$")


class DocumentError(Exception):
    """A document cannot be printed; ``code`` identifies the reason for the client."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


# region template helpers

def columns(left: Any, right: Any = "", width: int = LINE_WIDTH) -> str:
    """
    One line with ``left`` left-aligned and ``right`` right-aligned. Too long a left part is
    wrapped onto preceding lines, so the right part always ends up on the last line.
    """
    left_text: str = "" if left is None else " ".join(str(left).split())
    right_text: str = "" if right is None else str(right).strip()
    lines: list[str] = textwrap.wrap(left_text, width) or [""]
    if right_text:
        # the last line needs room for the right part and one separating space
        room: int = max(width - len(right_text) - 1, 1)
        if len(lines[-1]) > room:
            lines[-1:] = textwrap.wrap(lines[-1], room)
        lines[-1] = lines[-1].ljust(width - len(right_text)) + right_text
    return "\n".join(lines)


def money(value: Any) -> str:
    """
    Format a number as an amount in Euro, Austrian style ("EUR 1.234,50"); text passes.
    "EUR" instead of "€": the receipt printers can't print the euro sign.
    """
    if value is None or value == "" or isinstance(value, bool):
        return "" if value is None else str(value)
    try:
        amount: Decimal = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    if not amount.is_finite():
        return str(value)
    formatted: str = f"{amount.quantize(Decimal('0.01')):,.2f}"
    # 1,234.50 -> 1.234,50
    formatted = formatted.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"EUR {formatted}"


def vertical_table(labels: list[str], columns: int = 7,
                   heights: dict[str, int] | None = None, default_height: int = 5,
                   width: int = LINE_WIDTH, rotate_labels: bool = False) -> str:
    """
    A table drawn with box-drawing characters whose rows run down the paper: one band per
    label, the label's letters stacked in the right column (top to bottom), each band split
    into ``columns`` empty cells to write into (e.g. a tally sheet).

    ``heights`` sets the text lines of a band by label (else ``default_height``); a band is
    at least as high as its label is long. ``width``: characters per line of the font used.
    Print it with a line spacing equal to the font's character height (font b: 17, font a:
    24, ``<font spacing="17">``), else the vertical lines show gaps.

    ``rotate_labels``: print the letters rotated 90 degrees clockwise (``<rot>`` tags, so
    the result is markup: use ``{{!vertical_table(...)}}``, values are escaped here). Font a
    only: a rotated font a character (12x24 dots on its side) is exactly two columns wide,
    which the layout makes room for; in font b the right border would not be flush.
    """
    label_width: int = 3
    # left border + cells with their right borders + label column + right border
    cell_width: int = (width - 2 - label_width - columns) // columns
    if cell_width < 1:
        raise ValueError(f"{columns} columns don't fit in {width} characters")
    label_width = width - 2 - columns * (cell_width + 1)

    def border(left: str, middle: str, right: str) -> str:
        return left + middle.join("─" * w for w in [cell_width] * columns + [label_width]) \
            + right

    lines: list[str] = [border("┌", "┬", "┐")]
    for index, label in enumerate(labels):
        letters: str = "".join(str(label).split())
        height: int = max((heights or {}).get(label, default_height), len(letters))
        for row in range(height):
            letter: str = letters[row] if row < len(letters) else ""
            cells: str = "│".join(" " * cell_width for _ in range(columns))
            label_cell: str = letter.center(label_width)
            if rotate_labels and letter:
                # the rotated letter takes two columns
                left: int = (label_width - 1) // 2
                label_cell = (" " * left + f"<rot>{html.escape(letter)}</rot>"
                              + " " * (label_width - 2 - left))
            lines.append(f"│{cells}│{label_cell}│")
        last: bool = index == len(labels) - 1
        lines.append(border("└", "┴", "┘") if last else border("├", "┼", "┤"))
    return "\n".join(lines)

# endregion


def _check_name(kind: str, name: str) -> None:
    if not _NAME_RE.match(name):
        raise DocumentError(f"invalid_{kind}", f"Invalid {kind} name: {name!r}")


def render_document(template_name: str, context: dict[str, Any],
                    output_format: str = "escpos") -> bytes:
    """
    Expand ``print_templates/<template_name>.html`` with ``context`` (plus the helpers) and
    return ESC/POS bytes (``escpos``) or the HTML in iso-8859-1 (``html``).
    """
    _check_name("template", template_name)
    return _render_file(PRINTTEMPLATESPATH / f"{template_name}.html", context, output_format)


def _render_file(template_path: Path, context: dict[str, Any], output_format: str) -> bytes:
    try:
        template_content: str = template_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise DocumentError("no_template", f"Print template not found: {template_path}")

    namespace: dict[str, Any] = {
        "columns": columns, "money": money, "vertical_table": vertical_table,
        "LINE_WIDTH": LINE_WIDTH, **context}
    tmpl: step.Template = step.Template(template_content, strip=False, escape=True)
    html: str = tmpl.expand(namespace)

    if output_format == "html":
        return html.encode("iso-8859-1", errors="xmlcharrefreplace")
    if output_format == "escpos":
        parser: EscPosHTMLParser = EscPosHTMLParser(PRINTERPROFILE)
        parser.feed(html)
        parser.close()
        return parser.output
    raise ValueError(f"Unknown output format: {output_format}")


def spool_document(data: bytes, spool_folder: str, document_name: str) -> Path:
    """Write ``data`` to ``SPOOLDIR/<spool_folder>/<document_name>_<timestamp>``."""
    _check_name("spool_folder", spool_folder)
    _check_name("document", document_name)
    folder: Path = SPOOLDIR / spool_folder
    folder.mkdir(parents=True, exist_ok=True)
    stem: str = f"{document_name}_{datetime.now():%Y%m%d-%H%M%S}"
    path: Path = folder / stem
    counter: int = 1
    while path.exists():
        counter += 1
        path = folder / f"{stem}_{counter}"
    path.write_bytes(data)
    return path


# region documents

def _no_params(params: dict[str, Any]) -> dict[str, Any]:
    return {}


@dataclass(frozen=True)
class DocumentDef:
    # template path below PRINTTEMPLATESPATH, without ".html", e.g. "documents/Testdruck"
    template: str
    # builds the template namespace from the request parameters; raises DocumentError
    build_context: Callable[[dict[str, Any]], dict[str, Any]] = _no_params


def _dict(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _invoice_info_context(params: dict[str, Any]) -> dict[str, Any]:
    """Namespace for ``invoice_info.html`` from the message at ``params["message_path"]``."""
    message_path: Any = params.get("message_path")
    if not isinstance(message_path, str) or not message_path:
        raise DocumentError("missing_param", "Parameter message_path is required")
    try:
        message: messages.Message = messages.get_message(message_path)
    except FileNotFoundError:
        raise DocumentError("not_found", f"Message not found: {message_path}")
    action: messages.MessageAction | None = next(
        (a for a in message.actions if a.type == "invoice_info"), None)
    if action is None:
        raise DocumentError("not_found", f"Message has no invoice info: {message_path}")

    data: dict[str, Any] = _dict(action.data)
    invoice: dict[str, Any] = _dict(data.get("invoice_data"))
    organizer: dict[str, Any] = _dict(data.get("organizer_data"))
    # the invoice address replaces the organizer, if present (as in InvoiceInfo.vue)
    address: dict[str, Any] = _dict(invoice.get("address"))
    source: dict[str, Any] = address or organizer
    place_source: dict[str, Any] = address or _dict(organizer.get("address"))
    raw_items: list[Any] = invoice.get("items") or []
    items: list[dict[str, Any]] = [_dict(i) for i in raw_items if isinstance(i, dict)]

    def text(value: Any) -> str:
        return "" if value is None else str(value).strip()

    return {
        "date": text(data.get("date")),
        "time": text(data.get("time")),
        "event": text(data.get("event")),
        "party_label": "Rechnungsadresse" if address else "Veranstalter:in",
        "party_name": text(source.get("name")),
        "party_person": " ".join(
            p for p in (text(source.get("first_name")), text(source.get("last_name"))) if p),
        "party_street": text(place_source.get("street")),
        "party_place": " ".join(
            p for p in (text(place_source.get("zip")), text(place_source.get("city"))) if p),
        # an item has either a gross price or a text (e.g. billed by hours)
        "items": [{"item": text(i.get("item")),
                   "amount": text(i.get("text")) or money(i.get("brutto"))} for i in items],
        "total": money(invoice.get("total_brutto")),
        "payment": text(invoice.get("payment")),
        "comment": text(invoice.get("comment")),
    }


DOCUMENTS: dict[str, DocumentDef] = {
    "invoice_info": DocumentDef(template="invoice_info", build_context=_invoice_info_context),
}

# endregion


def _documents_dir() -> Path:
    return PRINTTEMPLATESPATH / DOCUMENTS_FOLDER


def list_template_documents() -> list[str]:
    """Names (file names without .html) of the template documents, sorted; hidden and
    ``_``-prefixed files (e.g. drafts) are left out."""
    folder: Path = _documents_dir()
    if not folder.is_dir():
        return []
    names: list[str] = [p.stem for p in folder.glob("*.html")
                        if p.is_file() and not p.name.startswith((".", "_"))]
    return sorted(names, key=str.casefold)


def _get_document(name: str) -> DocumentDef:
    """The registered document ``name``, else the template document ``name``."""
    definition: DocumentDef | None = DOCUMENTS.get(name)
    if definition is not None:
        return definition
    # only listed names: they can't reach outside the documents folder
    if name in list_template_documents():
        return DocumentDef(template=f"{DOCUMENTS_FOLDER}/{name}")
    raise DocumentError("unknown_document", f"Unknown document: {name}")


def _spool_name(name: str) -> str:
    """ASCII file name part for a document name, e.g. "Getränke Karte" -> "Getranke_Karte"."""
    ascii_name: str = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_name).strip("_") or "document"


def print_document(document: str, params: dict[str, Any], spool_folder: str) -> Path:
    """
    Render ``document`` (registered or template document) with ``params`` and spool it for
    ``spool_folder`` (the terminal).
    """
    definition: DocumentDef = _get_document(document)
    _check_name("spool_folder", spool_folder)
    now: datetime = datetime.now()
    context: dict[str, Any] = {
        "terminal": spool_folder,
        "now": now,
        "date": f"{now:%d.%m.%Y}",
        "time": f"{now:%H:%M}",
        **definition.build_context(params),
    }
    data: bytes = _render_file(
        PRINTTEMPLATESPATH / f"{definition.template}.html", context, "escpos")
    path: Path = spool_document(data, spool_folder, _spool_name(document))
    logger.info(f"Spooled document {document} to {path}")
    return path
