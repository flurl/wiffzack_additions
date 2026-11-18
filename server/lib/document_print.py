"""
Print arbitrary documents on the ESC/POS receipt printers.

A *document* is a ``step`` HTML template in ``PRINTTEMPLATESPATH`` plus a function that
builds the template namespace from request parameters (see :data:`DOCUMENTS`). The rendered
template is converted to ESC/POS by :class:`EscPosHTMLParser` and written to the spool
folder of a terminal (``SPOOLDIR/<terminal>/``), the same folders invoices are spooled to.

Templates are expanded with ``escape=True`` (``{{x}}`` is HTML-escaped, ``{{!x}}`` is raw)
and ``strip=False`` (keeps runs of spaces, which fixed-width columns rely on). Keep text
tightly inside tags (``<p>...</p>``): whitespace-only text between tags is not printed.

Helpers available in every template: ``columns(left, right)``, ``money(value)``,
``LINE_WIDTH``.

To add a document: add a template and an entry in :data:`DOCUMENTS`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import logging
from pathlib import Path
import re
import textwrap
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
    template_path: Path = PRINTTEMPLATESPATH / f"{template_name}.html"
    try:
        template_content: str = template_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise DocumentError("no_template", f"Print template not found: {template_path}")

    namespace: dict[str, Any] = {
        "columns": columns, "money": money, "LINE_WIDTH": LINE_WIDTH, **context}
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

@dataclass(frozen=True)
class DocumentDef:
    template: str
    # builds the template namespace from the request parameters; raises DocumentError
    build_context: Callable[[dict[str, Any]], dict[str, Any]]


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


def print_document(document: str, params: dict[str, Any], spool_folder: str) -> Path:
    """Render ``document`` with ``params`` and spool it for ``spool_folder`` (terminal)."""
    definition: DocumentDef | None = DOCUMENTS.get(document)
    if definition is None:
        raise DocumentError("unknown_document", f"Unknown document: {document}")
    _check_name("spool_folder", spool_folder)
    context: dict[str, Any] = definition.build_context(params)
    data: bytes = render_document(definition.template, context)
    path: Path = spool_document(data, spool_folder, document)
    logger.info(f"Spooled document {document} to {path}")
    return path
