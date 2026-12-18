import itertools
import os
import shutil
import sys
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymssql

SCRIPT_DIR: Path = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH: Path = SCRIPT_DIR / "../server/config.toml"
USER_CONFIG_DIR: Path = Path.home() / ".wiffzack_additions"
USER_CONFIG_PATH: Path = USER_CONFIG_DIR / "config.toml"

config: dict[str, Any] = {}
try:
    with open(DEFAULT_CONFIG_PATH, "rb") as f:
        config = tomllib.load(f)
except FileNotFoundError:
    print(
        f"Default configuration file not found at {DEFAULT_CONFIG_PATH}. Exiting.")
    sys.exit(1)
except tomllib.TOMLDecodeError as e:
    print(
        f"Error decoding default configuration file {DEFAULT_CONFIG_PATH}: {e}. Exiting.")
    sys.exit(1)

try:
    with open(USER_CONFIG_PATH, "rb") as f:
        config_user: dict[str, Any] = tomllib.load(f)
        # This is fine if client.toml replaces whole sections like [client]
        config |= config_user
except FileNotFoundError:
    print(
        f"Client config not found. Please create a '{USER_CONFIG_PATH}' file.")
    sys.exit(1)
except tomllib.TOMLDecodeError as e:
    print(
        f"Error decoding user configuration file {USER_CONFIG_PATH}: {e}. Exiting.")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Keyboard input (single keypresses, so arrow keys can be detected)
# ---------------------------------------------------------------------------

UP, DOWN, ENTER, BACKSPACE, EXIT, LIST, FORMAT, QUIT, DETAILS = (
    "UP", "DOWN", "ENTER", "BACKSPACE", "EXIT", "LIST", "FORMAT", "QUIT", "DETAILS")

if os.name == "nt":
    import msvcrt

    def read_key() -> str:
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):          # prefix for special keys
            code = msvcrt.getwch()
            return {"H": UP, "P": DOWN}.get(code, "")
        if ch == "\r":
            return ENTER
        if ch == "\x08":
            return BACKSPACE
        if ch in ("\x03", "\x1a"):          # Ctrl-C, Ctrl-Z
            return EXIT
        return ch
else:
    import termios
    import tty

    def read_key() -> str:
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            data = os.read(fd, 8)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        if data in (b"\x1b[A", b"\x1bOA"):
            return UP
        if data in (b"\x1b[B", b"\x1bOB"):
            return DOWN
        if data.startswith(b"\x1b"):         # other escape sequences: ignore
            return ""
        if data in (b"\r", b"\n"):
            return ENTER
        if data in (b"\x7f", b"\x08"):
            return BACKSPACE
        if data in (b"\x03", b"\x04"):      # Ctrl-C, Ctrl-D
            return EXIT
        return data.decode("utf-8", errors="ignore")


def prompt(text: str = "? ") -> str:
    """Line input that returns UP/DOWN immediately when an arrow key is pressed."""
    if not sys.stdin.isatty():
        return input(text)

    sys.stdout.write(text)
    sys.stdout.flush()
    buf = ""
    while True:
        key = read_key()
        if key in (UP, DOWN):
            sys.stdout.write("\n")
            return key
        if key in ("l", "L") and not buf:
            sys.stdout.write("\n")
            return LIST
        if key in ("f", "F") and not buf:
            sys.stdout.write("\n")
            return FORMAT
        if key in ("q", "Q") and not buf:
            sys.stdout.write("\n")
            return QUIT
        if key in ("d", "D") and not buf:
            sys.stdout.write("\n")
            return DETAILS
        if key == ENTER:
            sys.stdout.write("\n")
            return buf
        if key == EXIT:
            sys.stdout.write("\n")
            sys.exit()
        if key == BACKSPACE:
            if buf:
                buf = buf[:-1]
                sys.stdout.write("\b \b")
        elif key.isprintable():
            buf += key
            sys.stdout.write(key)
        sys.stdout.flush()


def confirm(text: str) -> bool:
    """Ask a yes/no question; j/y = yes, anything else = no."""
    if not sys.stdin.isatty():
        return input(text + " (j/n) ").strip().lower() in ("j", "y")
    sys.stdout.write(text + " (j/n) ")
    sys.stdout.flush()
    key = read_key()
    if key == EXIT:
        sys.stdout.write("\n")
        sys.exit()
    answer = key.lower() in ("j", "y")
    sys.stdout.write(("j" if answer else "n") + "\n")
    return answer


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

HOST = config["database"]["server"]
USER = config["database"]["username"]
PASSWORD = config["database"]["password"]
DATABASE = config["database"]["database"]

con = pymssql.connect(host=HOST, user=USER, password=PASSWORD,
                      database=DATABASE, tds_version=r"7.0")
cur = con.cursor()

cur.execute("""
    select checkpoint_info, checkpoint_id from journal_checkpoints
    where checkpoint_typ = 1
    order by CONVERT(DATE, CAST(checkpoint_info AS NVARCHAR(MAX)), 104) desc
""")
# checkpoints[n - 1] is checkpoint number n; number 1 is the newest
checkpoints: list[tuple[str, int]] = [(r[0], r[1]) for r in cur.fetchall()]

cur.execute("select top 1 rechnung_id from rechnungen_basis where checkpoint_tag is null")
has_open = cur.fetchone() is not None



# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

USE_COLOR = sys.stdout.isatty()
if USE_COLOR and os.name == "nt":
    os.system("")  # enables ANSI escape codes in the classic Windows console

BOLD = "\033[1m"
DIM = "\033[2m"
BOLD_ON_BLUE = "\033[1;97;44m"
RESET = "\033[0m"
WIDTH = 80

# Spreadsheet output separator. Semicolon, because the Windows console turns
# tabs into spaces when copying. In LibreOffice Calc, tick "Semicolon" in the
# Text Import dialog that opens on paste.
SEPARATOR = ";"
# Decimal separator for the spreadsheet output ("," for a German-locale
# LibreOffice/Excel, "." for an English one).
DECIMAL_SEPARATOR = ","

human_readable = True   # toggled with F
show_details = False    # toggled with D: Garderobe/Dienstleistungen breakdowns


def style(text: str, code: str) -> str:
    return code + text + RESET if USE_COLOR else text


def scroll_to_top() -> None:
    """Scroll everything on screen up into the scrollback, cursor to row 1.

    Unlike clearing the screen, earlier output stays reachable by scrolling up.
    """
    rows = shutil.get_terminal_size().lines
    # jump to the last row, push the whole screen up, go back to the top
    sys.stdout.write("\033[%d;1H" % rows + "\n" * rows + "\033[H")
    sys.stdout.flush()


def print_header(title: str) -> None:
    line = ("  " + title).ljust(WIDTH)
    if USE_COLOR:
        scroll_to_top()
        print(BOLD_ON_BLUE + line + RESET)
    else:
        print()
        print("#" * WIDTH)
        print(line.rstrip())
        print("#" * WIDTH)
    print()


def fmt_amount(value: Decimal | None, human: bool) -> str:
    value = value if value is not None else Decimal(0)
    if human:
        # 1234.5 -> "1.234,50"
        return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{value:.2f}".replace(".", DECIMAL_SEPARATOR)


def total_of(rows: list[tuple]) -> Decimal:
    return sum((r[2] or Decimal(0) for r in rows), Decimal(0))


def print_table(headers: list[str], rows: list[tuple]) -> None:
    """Box-drawn table, grouped by Kellner with subtotals and a grand total."""
    groups: list[list[tuple[list[str], bool]]] = []
    for kellner, items in itertools.groupby(rows, key=lambda r: r[0]):
        items = list(items)
        lines = [([str(kellner or "") if i == 0 else "", str(text or ""),
                   fmt_amount(amount, True)], False)
                 for i, (_, text, amount) in enumerate(items)]
        if len(items) > 1:
            lines.append((["", "Zwischensumme", fmt_amount(total_of(items), True)], True))
        groups.append(lines)
    footer = ["Summe", "", fmt_amount(total_of(rows), True)]

    all_cells = [headers, footer] + [cells for g in groups for cells, _ in g]
    widths = [max(len(c[i]) for c in all_cells) for i in range(3)]

    def rule(left: str, mid: str, right: str, fill: str = "─") -> None:
        print(left + mid.join(fill * (w + 2) for w in widths) + right)

    def row(cells: list[str], bold: bool = False) -> None:
        parts = [cells[0].ljust(widths[0]), cells[1].ljust(widths[1]),
                 cells[2].rjust(widths[2])]
        line = "│ " + " │ ".join(parts) + " │"
        print(style(line, BOLD) if bold else line)

    rule("┌", "┬", "┐")
    row(headers, bold=True)
    for lines in groups:
        rule("├", "┼", "┤")
        for cells, bold in lines:
            row(cells, bold)
    rule("╞", "╪", "╡", "═")
    row(footer, bold=True)
    rule("└", "┴", "┘")


def spreadsheet_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if SEPARATOR in text or '"' in text or "\n" in text:
        text = '"' + text.replace('"', '""') + '"'
    return text


def print_spreadsheet(headers: list[str], rows: list[tuple]) -> None:
    print(SEPARATOR.join(headers))
    for kellner, text, amount in rows:
        print(SEPARATOR.join([spreadsheet_cell(kellner), spreadsheet_cell(text),
                              fmt_amount(amount, False)]))
    print(SEPARATOR.join(["Summe", "", fmt_amount(total_of(rows), False)]))


def print_rows(headers: list[str], rows: list[tuple]) -> None:
    if human_readable:
        print_table(headers, rows)
    else:
        print_spreadsheet(headers, rows)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def run_report(number: int) -> None:
    if number == 0:
        title = "[0] ohne TA"
        condition = "checkpoint_tag is null"
        params = None
    else:
        info, checkpoint_id = checkpoints[number - 1]
        title = "[%s] %s" % (number, info)
        condition = "checkpoint_tag = %s"
        params = (checkpoint_id,)

    query = f"""
        select rechnung_kellnerKurzName, dbo.getWarengruppe(rechnung_detail_artikel_gruppe),
               sum(rechnung_detail_preis*rechnung_detail_menge)
        from rechnungen_details, rechnungen_basis
        where rechnung_detail_rechnung = rechnung_id
          and {condition}
        group by rechnung_kellnerKurzName, dbo.getWarengruppe(rechnung_detail_artikel_gruppe)
        order by 1, 2"""

    dienstleistungen_query = f"""
        select rechnung_kellnerKurzName, rechnung_detail_text,
               sum(rechnung_detail_preis*rechnung_detail_menge)
        from rechnungen_details, rechnungen_basis
        where rechnung_detail_rechnung = rechnung_id
          and {condition}
          and dbo.getWarengruppe(rechnung_detail_artikel_gruppe) = 'Dienstleistungen'
        group by rechnung_kellnerKurzName, rechnung_detail_text
        order by 1, 2"""

    garderoben_query = f"""
        select rechnung_kellnerKurzName, rechnung_detail_text,
               sum(rechnung_detail_preis*rechnung_detail_menge)
        from rechnungen_details, rechnungen_basis
        where rechnung_detail_rechnung = rechnung_id
          and {condition}
          and dbo.getWarengruppe(rechnung_detail_artikel_gruppe) = 'Garderobe'
        group by rechnung_kellnerKurzName, rechnung_detail_text
        order by 1, 2"""

    print_header(title)

    cur.execute(query, params)
    rows = cur.fetchall()
    if rows:
        print_rows(["Kellner", "Warengruppe", "Betrag"], rows)
    else:
        print("Keine Umsätze")
    print()

    if show_details:
        print_breakdown("Garderobe Aufschlüsselung", garderoben_query,
                        params, "Garderobe", "Keine Garderobe boniert")
        print_breakdown("Dienstleistungen Aufschlüsselung", dienstleistungen_query,
                        params, "Dienstleistung", "Keine Dienstleistungen boniert")


def print_breakdown(title: str, query: str, params: tuple | None,
                    column: str, empty_text: str) -> None:
    print(style(title, BOLD))
    cur.execute(query, params)
    rows = cur.fetchall()
    if rows:
        print_rows(["Kellner", column, "Betrag"], rows)
    else:
        print(empty_text)
    print()


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

lowest = 0 if has_open else 1     # smallest selectable number
highest = len(checkpoints)        # oldest checkpoint

if highest < lowest:
    print("Keine Checkpoints vorhanden.")
    sys.exit()


def format_name() -> str:
    return "Tabelle" if human_readable else "Tabellenkalkulation"


def print_list(current: int | None) -> None:
    entries = [(n, checkpoints[n - 1][0]) for n in range(highest, 0, -1)]
    if has_open:
        entries.append((0, "ohne TA"))
    print()
    for n, info in entries:
        line = "[%s] %s" % (n, info)
        if n == current:
            line = style(line + "  ◄", BOLD)
        print(line)
    print()


current: int | None = None
print_list(current)
while True:
    help_text = ("Nummer + Enter = wählen, ↑/↓ = älterer/neuerer Checkpoint, "
                 "L = Liste, F = Format (%s), D = Details aufschlüsseln (%s), "
                 "Q = Beenden" % (format_name(), "an" if show_details else "aus"))
    print(style(help_text, DIM))
    choice = prompt()

    if choice == LIST or choice.strip().lower() == "l":
        print_list(current)
        continue
    if choice == QUIT or choice.strip().lower() == "q":
        if confirm("Wirklich beenden?"):
            sys.exit()
        continue
    if choice == DETAILS or choice.strip().lower() == "d":
        show_details = not show_details
        print("Details aufschlüsseln: %s" % ("an" if show_details else "aus"))
        if current is not None:
            run_report(current)
        continue
    if choice == FORMAT or choice.strip().lower() == "f":
        human_readable = not human_readable
        print("Ausgabeformat: %s" % format_name())
        if current is not None:
            run_report(current)
        continue

    if choice == UP:          # up the list = older checkpoint
        target = 1 if current is None else current + 1
    elif choice == DOWN:      # down the list = newer checkpoint
        target = lowest if current is None else current - 1
    elif choice.strip() == "":
        continue
    else:
        try:
            target = int(choice)
        except ValueError:
            continue

    if not lowest <= target <= highest:
        if choice in (UP, DOWN):
            print("(Ende der Liste)")
        else:
            print("Ungültige Auswahl")
        continue

    current = target
    run_report(current)