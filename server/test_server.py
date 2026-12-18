# type: ignore
import types
from unittest.mock import MagicMock, patch, ANY
import pathlib
from pathlib import Path
import io
import re
import json as pyjson

from flask import Flask, Response
import pytest

import server
from datetime import date, datetime, timedelta
from email.message import EmailMessage

import pymssql

from lib import messages, checklist, mail_import, address_sync, document_print
from wiffzack.db_connection import DatabaseConnection, render_query
from wiffzack.db_repository import DatabaseRepository
from wiffzack.types import AddressValues


@pytest.fixture(autouse=True)
def no_real_database(monkeypatch):
    """Safety net for every test: opening a real database connection fails, so no test can
    ever read from or write to the Wiffzack database."""
    def refuse(*args, **kwargs):
        raise AssertionError("Tests must not connect to the real database")
    monkeypatch.setattr("wiffzack.db_connection.pymssql.connect", refuse)

# Test mk_response returns JSON when Accept header is application/json


def test_mk_response_json():
    app = Flask(__name__)
    with app.test_request_context(headers={"Accept": "application/json"}):
        resp = server.mk_response([1, 2, 3])
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert data["data"] == [1, 2, 3]


def test_wants_json_response_json():
    app = Flask(__name__)
    with app.test_request_context(headers={"Accept": "application/json"}):
        assert server.wants_json_response() is True


def test_wants_json_response_html():
    app = Flask(__name__)
    with app.test_request_context(headers={"Accept": "text/html"}):
        assert server.wants_json_response() is False


def test_serve_vue_app_index(monkeypatch):
    app = server.app
    monkeypatch.setattr(server, "STATIC_FOLDER", pathlib.Path(app.root_path))
    # Use Flask's Response object for a valid response
    monkeypatch.setattr(server, "send_from_directory", lambda folder, filename: Response(
        "<html>dummy index</html>", status=200, mimetype="text/html"))
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    with app.test_client() as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert resp.is_json is False
        assert b"dummy index" in resp.data


def test_api_jotd(monkeypatch):
    app = server.app
    # Patch Path.is_file to always return True
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    # Patch open to return a fake file object
    fake_jokes = [
        {"id": 1, "body": "Why did the chicken cross the road? To get to the other side!"}]
    fake_file = io.StringIO(pyjson.dumps(fake_jokes))
    monkeypatch.setattr("builtins.open", lambda *a, **kw: fake_file)
    # Patch json.load to load from our fake file
    monkeypatch.setattr(pyjson, "load", lambda f: fake_jokes)
    with app.test_client() as client:
        resp = client.get("/api/jotd")
        assert resp.status_code == 200
        assert resp.is_json
        assert b"chicken cross the road" in resp.data


def test_api_alarm_trigger_success(monkeypatch):
    app = server.app
    # Patch config to provide a known alarm URL template
    server.config["alarm"] = {"url": "http://dummy/alarm/{location}"}

    # Patch urllib.request.urlopen to simulate a successful response
    class DummyResponse:
        def __init__(self):
            self.status = 200

        def read(self):
            return b"OK"

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            pass

    monkeypatch.setattr("urllib.request.urlopen",
                        lambda url, timeout=10: DummyResponse())
    with app.test_client() as client:
        resp = client.get("/api/alarm/trigger/testlocation")
        assert resp.status_code == 200
        assert resp.is_json
        assert b"Alarm triggered successfully" in resp.data


def test_api_restart_success(monkeypatch):
    app = server.app
    # Patch Path.touch to do nothing
    monkeypatch.setattr(Path, "touch", lambda self: None)
    with app.test_client() as client:
        resp = client.get("/api/restart")
        assert resp.status_code == 200
        assert resp.is_json
        assert b"Server restart signaled" in resp.data


def test_api_recipe_list(monkeypatch):
    app = server.app
    # Create a mock database object with a get_receipes method

    class MockDB:
        def get_receipes(self):
            return [
                ("Pizza", 2, "Cheese", "kg"),
                ("Pizza", 1, "Tomato", "kg"),
            ]
    # Patch get_db to return our mock database
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/recipe/list")
        assert resp.status_code == 200
        assert resp.is_json
        assert b"Pizza" in resp.data
        assert b"Cheese" in resp.data
        assert b"Tomato" in resp.data


@pytest.fixture
def message_tree(tmp_path, monkeypatch):
    """
    Message root with:
      single/Single.txt                      -> single message (old format)
      html_msg/Page.html + script.js         -> single HTML message with asset
      cat/Loose.txt                          -> loose message in a category
      cat/sub_msg/Sub.txt                    -> single message inside a category
      cat/nested/deep/Deep.txt               -> nested category
      empty/                                 -> ignored
      root.txt                               -> loose message in the root
    """
    files = {
        "single/Single.txt": "single",
        "html_msg/Page.html": "<h1>page</h1>",
        "html_msg/script.js": "// js",
        "cat/Loose.txt": "loose",
        "cat/sub_msg/Sub.txt": "sub",
        "cat/nested/deep/Deep.txt": "deep",
        "root.txt": "root",
    }
    for rel, content in files.items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(messages, "MESSAGEDIR", tmp_path)
    return tmp_path


def test_messages_list_root(message_tree):
    """Root listing: folders with subfolders are categories, leaf folders are single
    messages (backwards compatible with the old one-folder-per-message format),
    loose files are messages, empty folders are skipped; all sorted by name."""
    listing = messages.list_folder("")
    assert listing.path == ""
    assert [(f.path, f.name) for f in listing.folders] == [("cat", "cat")]
    assert [m.path for m in listing.messages] == [
        "html_msg/Page.html", "root.txt", "single/Single.txt"]
    assert all(m.folder == "" for m in listing.messages)
    assert all(m.content == "" for m in listing.messages)


def test_messages_list_category(message_tree):
    """A category lists its subcategories and both loose and folder messages."""
    listing = messages.list_folder("cat")
    assert [f.path for f in listing.folders] == ["cat/nested"]
    assert [m.path for m in listing.messages] == ["cat/Loose.txt", "cat/sub_msg/Sub.txt"]
    assert all(m.folder == "cat" for m in listing.messages)


def test_messages_list_rejects_message_folder_and_traversal(message_tree):
    """Listing a single-message folder, a missing folder or a path outside the root
    raises FileNotFoundError (guards against `..` path traversal)."""
    for bad in ["single", "does_not_exist", "..", "cat/../.."]:
        with pytest.raises(FileNotFoundError):
            messages.list_folder(bad)


def test_messages_get_message(message_tree):
    """get_message returns content and the folder the message is listed in:
    for a single-message folder that is the folder's parent, for a loose file its own folder."""
    sub = messages.get_message("cat/sub_msg/Sub.txt")
    assert (sub.name, sub.type, sub.content, sub.folder) == ("Sub", "txt", "sub", "cat")
    loose = messages.get_message("cat/Loose.txt")
    assert loose.folder == "cat"
    page = messages.get_message("html_msg/Page.html")
    assert (page.type, page.folder) == ("html", "")


def test_messages_get_message_rejects_invalid(message_tree):
    """Non-message files, folders, missing files and paths escaping the root are rejected."""
    for bad in ["html_msg/script.js", "cat", "missing.txt", "../outside.txt"]:
        with pytest.raises(FileNotFoundError):
            messages.get_message(bad)


def test_api_get_messages(monkeypatch):
    """GET /api/message/list returns the root listing (folders + messages) as JSON."""
    app = server.app
    calls = []

    def fake_list_folder(path):
        calls.append(path)
        return messages.MessageListing(
            path="",
            folders=[messages.MessageFolder(path="cat", name="cat")],
            messages=[messages.Message(path="foo/bar.txt", name="bar", type="txt")])
    monkeypatch.setattr(server.messages, "list_folder", fake_list_folder)
    with app.test_client() as client:
        resp = client.get("/api/message/list")
        data = resp.get_json()
        assert resp.status_code == 200
        assert data["success"] is True
        assert data["folders"] == [{"path": "cat", "name": "cat"}]
        assert data["messages"][0]["path"] == "foo/bar.txt"
        assert calls == [""]


def test_api_get_messages_subfolder(monkeypatch):
    """GET /api/message/list/<nested path> passes the whole folder path through
    (and is not swallowed by the /api/message/<path> route)."""
    app = server.app
    calls = []
    monkeypatch.setattr(server.messages, "list_folder",
                        lambda path: calls.append(path) or messages.MessageListing(path=path))
    with app.test_client() as client:
        resp = client.get("/api/message/list/cat/nested")
        assert resp.get_json()["success"] is True
        assert calls == ["cat/nested"]


def test_api_get_messages_folder_not_found(monkeypatch):
    """An unknown folder yields success False with HTTP 200 (project error convention)."""
    def raise_fnf(path):
        raise FileNotFoundError(path)
    monkeypatch.setattr(server.messages, "list_folder", raise_fnf)
    with server.app.test_client() as client:
        resp = client.get("/api/message/list/nope")
        assert resp.status_code == 200
        assert resp.get_json()["success"] is False


def test_api_send_message(monkeypatch):
    """GET /api/message/<nested file path> returns the message including content."""
    app = server.app
    calls = []
    monkeypatch.setattr(server.messages, "get_message",
                        lambda path: calls.append(path) or messages.Message(
                            path=path, name="bar", type="txt", content="hello", folder="cat"))
    with app.test_client() as client:
        resp = client.get("/api/message/cat/foo/bar.txt")
        msg = resp.get_json()["data"]["message"]
        assert calls == ["cat/foo/bar.txt"]
        assert (msg["name"], msg["content"], msg["folder"]) == ("bar", "hello", "cat")


def test_api_send_message_not_found(monkeypatch):
    """A missing message yields success False."""
    def raise_fnf(path):
        raise FileNotFoundError(path)
    monkeypatch.setattr(server.messages, "get_message", raise_fnf)
    with server.app.test_client() as client:
        assert client.get("/api/message/x/y.txt").get_json()["success"] is False


def test_api_send_html_message(message_tree):
    """/message/html/<file path> serves the HTML file and its relatively referenced assets
    from the message tree; paths escaping the root give 404."""
    with server.app.test_client() as client:
        resp = client.get("/message/html/html_msg/Page.html")
        assert resp.status_code == 200
        assert b"<h1>page</h1>" in resp.data
        resp.close()
        resp = client.get("/message/html/html_msg/script.js")
        assert resp.status_code == 200
        resp.close()
        assert client.get("/message/html/../server.py").status_code == 404


# region Message metadata, actions and mail import


@pytest.fixture
def msg_root(tmp_path, monkeypatch):
    """Empty message root."""
    monkeypatch.setattr(messages, "MESSAGEDIR", tmp_path)
    return tmp_path


def _write_dated_message(root, rel_folder, valid_from, valid_until):
    folder = root / rel_folder
    folder.mkdir(parents=True)
    (folder / "Msg.txt").write_text("hi", encoding="utf-8")
    (folder / messages.META_FILENAME).write_text(
        pyjson.dumps({"valid_from": valid_from, "valid_until": valid_until}), encoding="utf-8")
    return folder


def test_messages_date_bound_visibility(msg_root):
    """A message valid 2026-11-14..15 is listed and readable on both days only;
    the day before and the day after the range it is hidden (requirement: shown on the
    given date and the day after)."""
    _write_dated_message(msg_root, "cat/dated", "2026-11-14", "2026-11-15")
    (msg_root / "cat" / "Other.txt").write_text("x", encoding="utf-8")
    for day, visible in [(date(2026, 11, 13), False), (date(2026, 11, 14), True),
                         (date(2026, 11, 15), True), (date(2026, 11, 16), False)]:
        names = [m.name for m in messages.list_folder("cat", today=day).messages]
        assert ("Msg" in names) is visible, day
        if visible:
            assert messages.get_message("cat/dated/Msg.txt", today=day).content == "hi"
        else:
            with pytest.raises(FileNotFoundError):
                messages.get_message("cat/dated/Msg.txt", today=day)


def test_messages_report_validity_dates(msg_root):
    """Listed and fetched messages carry their validity dates so the UI can show the date
    of a date-bound message; undated and loose messages have None."""
    _write_dated_message(msg_root, "cat/dated", "2026-11-14", "2026-11-15")
    _write_dated_message(msg_root, "cat/undated", None, None)
    (msg_root / "cat" / "Loose.txt").write_text("x", encoding="utf-8")
    listed = {m.path: (m.valid_from, m.valid_until)
              for m in messages.list_folder("cat", today=date(2026, 11, 14)).messages}
    assert listed == {"cat/dated/Msg.txt": ("2026-11-14", "2026-11-15"),
                      "cat/undated/Msg.txt": (None, None),
                      "cat/Loose.txt": (None, None)}
    msg = messages.get_message("cat/dated/Msg.txt", today=date(2026, 11, 15))
    assert (msg.valid_from, msg.valid_until) == ("2026-11-14", "2026-11-15")


def test_messages_delete_expired(msg_root):
    """delete_expired removes only message folders whose valid_until lies before today;
    current, future and undated messages stay."""
    _write_dated_message(msg_root, "acc/old", "2026-11-10", "2026-11-11")
    _write_dated_message(msg_root, "acc/current", "2026-11-14", "2026-11-15")
    _write_dated_message(msg_root, "acc/undated", None, None)
    assert messages.delete_expired(today=date(2026, 11, 14)) == 1
    assert sorted(p.name for p in (msg_root / "acc").iterdir()) == ["current", "undated"]


def test_messages_actions(msg_root):
    """get_message returns known action files (<type>.json) of a message folder as actions;
    unknown types and invalid JSON are ignored."""
    folder = msg_root / "cat" / "inv"
    folder.mkdir(parents=True)
    (folder / "Inv.txt").write_text("body", encoding="utf-8")
    (folder / "invoice_info.json").write_text('{"invoice": 42}', encoding="utf-8")
    (folder / "unknown_action.json").write_text('{"x": 1}', encoding="utf-8")
    msg = messages.get_message("cat/inv/Inv.txt")
    assert [(a.type, a.data) for a in msg.actions] == [("invoice_info", {"invoice": 42})]

    (folder / "invoice_info.json").write_text("{broken", encoding="utf-8")
    assert messages.get_message("cat/inv/Inv.txt").actions == []


def test_messages_loose_file_has_no_actions(msg_root):
    """Action files only belong to single-message folders: a loose message in a category
    must not pick up an invoice_info.json lying next to it."""
    (msg_root / "cat" / "sub" / "deep").mkdir(parents=True)
    (msg_root / "cat" / "Loose.txt").write_text("x", encoding="utf-8")
    (msg_root / "cat" / "invoice_info.json").write_text("{}", encoding="utf-8")
    assert messages.get_message("cat/Loose.txt").actions == []


def test_api_send_message_includes_actions(monkeypatch):
    """GET /api/message/<path> serialises the message's actions."""
    monkeypatch.setattr(server.messages, "get_message", lambda path: messages.Message(
        path=path, name="n", type="txt",
        actions=[messages.MessageAction(type="invoice_info", data={"a": 1})]))
    with server.app.test_client() as client:
        msg = client.get("/api/message/x/n.txt").get_json()["data"]["message"]
        assert msg["actions"] == [{"type": "invoice_info", "data": {"a": 1}, "state": {}}]


def test_sanitize_name():
    """sanitize_name produces safe, non-hidden Windows file names and falls back when empty."""
    assert messages.sanitize_name('a/b\\c:d*e?"f<g>|h') == "a_b_c_d_e__f_g__h"
    assert messages.sanitize_name("  ..hidden. ") == "hidden"
    assert messages.sanitize_name("CON") == "_CON"
    assert messages.sanitize_name("nul.txt") == "_nul.txt"
    assert messages.sanitize_name("multi   space\ttab") == "multi space tab"
    assert messages.sanitize_name("x" * 100) == "x" * 80
    assert messages.sanitize_name(" ... ") == "Nachricht"


def test_create_message(msg_root):
    """create_message writes body, metadata and attachments into a new message folder;
    a second message with the same (case-insensitive) name gets a ' (2)' suffix and no
    temporary folder is left behind."""
    path = messages.create_message("acc", "Bier ist aus", "body", {"message_id": "<1>"},
                                   {"invoice_info.json": b'{"a": 1}'})
    assert path == "acc/Bier ist aus/Bier ist aus.txt"
    folder = msg_root / "acc" / "Bier ist aus"
    assert (folder / "Bier ist aus.txt").read_text(encoding="utf-8") == "body"
    assert pyjson.loads((folder / messages.META_FILENAME).read_text())["message_id"] == "<1>"
    assert (folder / "invoice_info.json").read_bytes() == b'{"a": 1}'

    path2 = messages.create_message("acc", "bier IST aus", "other")
    assert path2 == "acc/bier IST aus (2)/bier IST aus.txt"
    assert not [p for p in (msg_root / "acc").iterdir() if p.name.startswith(".tmp")]
    assert messages.find_by_message_id("acc", "<1>") is True
    assert messages.find_by_message_id("acc", "<2>") is False


def _account(address="1st_floor@example.org", **kwargs):
    defaults = dict(server="imap.example", port=993, ssl=True, username=address,
                    password="pw", pin="1234")
    defaults.update(kwargs)
    return mail_import.MailAccount(address=address, **defaults)


def test_parse_subject():
    """Subjects follow 'PIN [YYYY-MM-DD] SUBJECT': the PIN must be the exact first token,
    an optional valid date follows, the rest is the name (fallback: date or 'Nachricht')."""
    p = mail_import.parse_subject
    assert p("1234 Bier ist aus", "1234") == mail_import.ParsedSubject("Bier ist aus")
    assert p("  1234   2026-11-14   Party  ", "1234") == mail_import.ParsedSubject(
        "Party", date(2026, 11, 14))
    assert p("1234 2026-11-14", "1234") == mail_import.ParsedSubject(
        "2026-11-14", date(2026, 11, 14))
    assert p("1234", "1234") == mail_import.ParsedSubject("Nachricht")
    assert p("1234 2026-11-14x text", "1234") == mail_import.ParsedSubject("2026-11-14x text")
    assert p("12345 text", "1234") is None      # PIN must not just be a prefix
    assert p("Fwd: 1234 text", "1234") is None
    assert p("1234 2026-13-40 text", "1234") is None  # invalid date -> ignored
    assert p("anything", "") is None            # no PIN configured -> import nothing


def test_account_folder_names():
    """Folder = local part of the address; if local parts clash, all clashing accounts use the
    full address (independent of config order); an explicit folder wins; still clashing
    accounts are skipped."""
    accounts = [_account("1st_floor@example.org"), _account("info@a.at"),
                _account("INFO@b.at"), _account("bar@x.at", folder="Bar Team"),
                _account("other@x.at", folder="1st_floor")]
    assert mail_import.account_folder_names(accounts) == {
        "1st_floor@example.org": "1st_floor",
        "info@a.at": "info@a.at",
        "INFO@b.at": "INFO@b.at",
        "bar@x.at": "Bar Team",
    }


def test_load_accounts_defaults():
    """Accounts inherit PIN and IMAP folder names from [mail]; username defaults to the
    address, port to 993 (SSL) or 143 (STARTTLS); accounts missing required keys are skipped."""
    cfg = {"mail": {"pin": "9", "processed_folder": "INBOX.done", "accounts": [
        {"address": "a@x.at", "server": "s", "password": "p"},
        {"address": "b@x.at", "server": "s", "password": "p", "ssl": False, "pin": "7"},
        {"address": "broken@x.at"},
    ]}}
    a, b = mail_import.load_accounts(cfg)
    assert (a.username, a.port, a.pin, a.processed_folder, a.ignored_folder) == (
        "a@x.at", 993, "9", "INBOX.done", "ignored")
    assert (b.port, b.ssl, b.pin) == (143, False, "7")


def _mail(subject, text=None, html=None, attachments=(), message_id="<m1@x>"):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = "chef@example.org"
    msg["Message-ID"] = message_id
    msg["Date"] = "Sat, 14 Nov 2026 10:00:00 +0100"
    if text is not None:
        msg.set_content(text)
        if html is not None:
            msg.add_alternative(html, subtype="html")
    elif html is not None:
        msg.set_content(html, subtype="html")
    for name, data in attachments:
        msg.add_attachment(data, maintype="application", subtype="json", filename=name)
    return msg


def test_extract_body():
    """The plain text part is preferred; HTML-only mails are converted to text with
    scripts/styles dropped (no sender HTML is ever served)."""
    assert mail_import.extract_body(_mail("s", text="plain", html="<b>html</b>")) == "plain"
    html = ("<html><head><style>p{}</style></head><body><p>Hallo &amp; Servus</p>"
            "<script>alert(1)</script><p>Zeile<br>zwei</p></body></html>")
    assert mail_import.extract_body(_mail("s", html=html)) == "Hallo & Servus\n\nZeile\nzwei"


def test_iter_action_attachments():
    """Only known action JSON attachments are kept (name matched case-insensitively);
    invalid JSON and other attachments are dropped."""
    msg = _mail("s", text="t", attachments=[
        ("Invoice_Info.json", b'{"nr": 1}'), ("other.json", b"{}")])
    assert [(n, pyjson.loads(d)) for n, d in mail_import.iter_action_attachments(msg)] == [
        ("invoice_info.json", {"nr": 1})]
    broken = _mail("s", text="t", attachments=[("invoice_info.json", b"{nope")])
    assert list(mail_import.iter_action_attachments(broken)) == []


class FakeIMAP:
    """Minimal imaplib.IMAP4 stand-in recording the commands issued."""

    def __init__(self, mails, caps=("IMAP4REV1", "MOVE")):
        self.mails = mails  # uid (str) -> raw mail bytes
        self.caps = caps
        self.calls = []
        self.created = []
        self.logged_out = False

    def capability(self):
        return "OK", [" ".join(self.caps).encode()]

    def create(self, mailbox):
        self.created.append(mailbox)
        return "NO", [b"[ALREADYEXISTS]"]

    def select(self, mailbox):
        self.calls.append(("SELECT", mailbox))
        return "OK", [str(len(self.mails)).encode()]

    def uid(self, command, *args):
        self.calls.append((command, *args))
        if command == "SEARCH":
            return "OK", [" ".join(self.mails).encode()]
        if command == "FETCH":
            return "OK", [(b"1 (UID 1 BODY[] {1}", self.mails[args[0]]), b")"]
        return "OK", [b""]

    def expunge(self):
        self.calls.append(("EXPUNGE_ALL",))
        return "OK", [b""]

    def logout(self):
        self.logged_out = True


def _run_account(monkeypatch, fake, account=None):
    monkeypatch.setattr(mail_import, "_connect", lambda acc: fake)
    mail_import.process_account(account or _account(), "1st_floor")


def test_process_account_imports_and_ignores(msg_root, monkeypatch):
    """A mail with the PIN becomes a date-bound message (valid on the date and the day after)
    with its action attachment, is flagged \\Seen and moved to 'processed'; a mail without
    the PIN is flagged \\Seen and moved to 'ignored'. IMAP folders are created up front."""
    fake = FakeIMAP({
        "1": _mail("1234 2026-11-14 Bier ist aus", text="Kein Bier",
                    attachments=[("invoice_info.json", b'{"nr": 7}')]).as_bytes(),
        "2": _mail("Newsletter", text="spam", message_id="<m2@x>").as_bytes(),
    })
    _run_account(monkeypatch, fake)

    assert fake.created == ['"processed"', '"ignored"']
    assert ("STORE", "1", "+FLAGS", "(\\Seen)") in fake.calls
    assert ("MOVE", "1", '"processed"') in fake.calls
    assert ("STORE", "2", "+FLAGS", "(\\Seen)") in fake.calls
    assert ("MOVE", "2", '"ignored"') in fake.calls
    assert ("FETCH", "1", "(BODY.PEEK[])") in fake.calls
    assert fake.logged_out

    msg = messages.get_message("1st_floor/Bier ist aus/Bier ist aus.txt",
                               today=date(2026, 11, 15))
    assert msg.content == "Kein Bier"
    assert msg.folder == "1st_floor"
    assert [(a.type, a.data) for a in msg.actions] == [("invoice_info", {"nr": 7})]
    meta = pyjson.loads(
        (msg_root / "1st_floor" / "Bier ist aus" / messages.META_FILENAME).read_text())
    assert (meta["valid_from"], meta["valid_until"]) == ("2026-11-14", "2026-11-15")
    assert meta["message_id"] == "<m1@x>"


def test_process_account_copy_fallback(msg_root, monkeypatch):
    """Without the MOVE capability mails are copied, flagged \\Deleted and expunged
    (UID EXPUNGE with UIDPLUS, so other deleted mails in the inbox are not touched)."""
    fake = FakeIMAP({"5": _mail("1234 Hallo", text="x").as_bytes()},
                    caps=("IMAP4REV1", "UIDPLUS"))
    _run_account(monkeypatch, fake)
    assert ("COPY", "5", '"processed"') in fake.calls
    assert ("STORE", "5", "+FLAGS", "(\\Deleted)") in fake.calls
    assert ("EXPUNGE", "5") in fake.calls
    assert not any(c[0] == "MOVE" for c in fake.calls)


def test_process_account_duplicate_message_id(msg_root, monkeypatch):
    """A mail whose Message-ID was already imported (e.g. the previous move failed) is not
    saved a second time but still moved to 'processed'."""
    raw = _mail("1234 Hallo", text="x").as_bytes()
    _run_account(monkeypatch, FakeIMAP({"1": raw}))
    fake = FakeIMAP({"9": raw})
    _run_account(monkeypatch, fake)
    assert [p.name for p in (msg_root / "1st_floor").iterdir()] == ["Hallo"]
    assert ("MOVE", "9", '"processed"') in fake.calls


def test_process_account_failing_mail_is_ignored(msg_root, monkeypatch):
    """If importing a mail raises, it is moved to 'ignored' (so it doesn't fail on every
    poll) and the remaining mails are still processed."""
    fake = FakeIMAP({"1": b"x", "2": _mail("1234 Ok", text="x").as_bytes()})

    def boom(msg, account, folder_name):
        if msg.get("Subject") is None:
            raise RuntimeError("boom")
        return original(msg, account, folder_name)
    original = mail_import.import_mail
    monkeypatch.setattr(mail_import, "import_mail", boom)
    _run_account(monkeypatch, fake)
    assert ("MOVE", "1", '"ignored"') in fake.calls
    assert ("MOVE", "2", '"processed"') in fake.calls


def test_connect_uses_ssl_and_login(monkeypatch):
    """SSL accounts connect via IMAP4_SSL with a timeout and log in with username/password."""
    created = {}

    class FakeSSL:
        def __init__(self, host, port, timeout):
            created.update(host=host, port=port, timeout=timeout)

        def login(self, user, password):
            created.update(user=user, password=password)
    monkeypatch.setattr(mail_import.imaplib, "IMAP4_SSL", FakeSSL)
    mail_import._connect(_account(username="u"))
    assert created == {"host": "imap.example", "port": 993,
                       "timeout": mail_import.IMAP_TIMEOUT_SECS, "user": "u", "password": "pw"}


def test_poll_once_deletes_expired_and_isolates_accounts(msg_root, monkeypatch):
    """poll_once deletes expired messages and keeps processing the next account when one
    account fails (e.g. server unreachable)."""
    _write_dated_message(msg_root, "acc/old", "2000-01-01", "2000-01-02")
    seen = []

    def fake_process(account, folder_name):
        seen.append(folder_name)
        if folder_name == "a":
            raise OSError("unreachable")
    monkeypatch.setattr(mail_import, "process_account", fake_process)
    cfg = {"mail": {"pin": "1", "accounts": [
        {"address": "a@x.at", "server": "s", "password": "p"},
        {"address": "b@x.at", "server": "s", "password": "p"}]}}
    mail_import.poll_once(cfg)
    assert seen == ["a", "b"]
    assert not (msg_root / "acc" / "old").exists()


def test_start_background_import_disabled():
    """No thread is started when the import is disabled or has no accounts."""
    assert mail_import.start_background_import({}) is None
    assert mail_import.start_background_import({"mail": {"enabled": True}}) is None

# endregion


# region Address sync (invoice address -> adressen_basis)


class FakeCursor:
    """Stands in for the pymssql cursor: records statements, answers SELECTs from `rows`."""

    def __init__(self, select_rows=None, insert_id=123):
        self.select_rows = select_rows if select_rows is not None else []
        self.insert_id = insert_id
        self.executed = []
        self._last = None

    def execute(self, query, params=()):
        self.executed.append((" ".join(query.split()), tuple(params)))
        self._last = query.strip().upper()

    def fetchall(self):
        if self._last.startswith("SELECT"):
            return self.select_rows
        if self._last.startswith("SET NOCOUNT ON"):
            return [(self.insert_id,)]
        raise pymssql.OperationalError("no resultset")

    def writes(self):
        return [q for q, _ in self.executed if not q.upper().startswith("SELECT")]


def _repo(cursor):
    conn = DatabaseConnection()
    conn.cursor = cursor
    conn.connection = MagicMock()
    return DatabaseRepository(conn), conn.connection


SYNC_ACCOUNT = "1st_floor@example.org"


def _sync_cfg(write_enabled=False, recipients=("office@example.org",)):
    return {"address_sync": {"write_enabled": write_enabled,
                             "notify_recipients": list(recipients)},
            "mail": {"accounts": [{"address": SYNC_ACCOUNT, "server": "imap.x",
                                   "password": "pw"}]}}


def _invoice_message(address, name="Rechnungsinfo"):
    data = {"date": "So. 15.11.2026", "time": "23:00", "event": "blonde",
            "invoice_data": {"items": []}}
    if address is not None:
        data["invoice_data"]["address"] = address
    return messages.create_message(
        "1st_floor", name, "body",
        {"account": SYNC_ACCOUNT, "from": "it@example.org"},
        {"invoice_info.json": pyjson.dumps(data).encode()})


ADDRESS = {"wz_id": "47", "name": "Musterverein für Testkultur", "first_name": "Max",
           "last_name": "Mustermann", "street": "Teststraße 2", "zip": "1234",
           "city": "Musterstadt"}
DB_ROW = ("Musterverein für Testkultur", "Max", "Mustermann", "Teststraße 1", "1234",
          "Musterstadt")


@pytest.fixture
def sent_mails(monkeypatch):
    """Captures mails instead of sending them."""
    mails = []
    monkeypatch.setattr(mail_import, "send_mail", lambda account, recipients, subject, body:
                        mails.append({"from": account.address, "to": recipients,
                                      "subject": subject, "body": body}))
    return mails


def test_render_query():
    """render_query shows parameters as SQL literals (quotes escaped, NULL), and a value that
    itself contains %s is not substituted again."""
    assert render_query("UPDATE t SET a = %s,\n b = %s WHERE id = %s",
                        ("O'Brien", None, 5)) == "UPDATE t SET a = 'O''Brien', b = NULL WHERE id = 5"
    assert render_query("x = %s AND y = %s", ("%s", "z")) == "x = '%s' AND y = 'z'"


def test_execute_write_dry_run_sends_nothing(caplog):
    """In dry-run mode execute_write only logs the statement and never touches the cursor."""
    conn = DatabaseConnection()
    conn.cursor = MagicMock()
    with caplog.at_level("INFO"):
        assert conn.execute_write("DELETE FROM x WHERE id = %s", (1,), dry_run=True) is None
    conn.cursor.execute.assert_not_called()
    assert "DRY-RUN, not executed: DELETE FROM x WHERE id = 1" in caplog.text


def test_repository_address_writes_dry_run():
    """insert_address/update_address with dry_run send nothing to the database and don't
    commit, but return the statement that would run."""
    cursor = FakeCursor()
    repo, connection = _repo(cursor)
    insert = repo.insert_address(AddressValues(*DB_ROW), dry_run=True)
    update = repo.update_address(47, AddressValues(*DB_ROW), dry_run=True)
    assert cursor.executed == []
    connection.commit.assert_not_called()
    assert (insert.executed, insert.new_id) == (False, None)
    assert "INSERT INTO adressen_basis" in insert.statements[0]
    assert "'Teststraße 1'" in insert.statements[0]
    assert update.statements[0].endswith("WHERE adresse_id = 47")


def test_repository_address_writes_enabled():
    """With writes enabled the insert returns SCOPE_IDENTITY as new id and commits; the update
    passes the values and the id as parameters (no string formatting) and commits."""
    cursor = FakeCursor(insert_id=815)
    repo, connection = _repo(cursor)
    insert = repo.insert_address(AddressValues(*DB_ROW), dry_run=False)
    assert (insert.executed, insert.new_id) == (True, 815)
    assert cursor.executed[0][1] == DB_ROW
    repo.update_address(47, AddressValues(*DB_ROW), dry_run=False)
    assert cursor.executed[1][1] == (*DB_ROW, 47)
    assert connection.commit.call_count == 2


def test_repository_address_write_error_rolls_back():
    """A failing write is rolled back and re-raised, nothing is committed."""
    repo, connection = _repo(MagicMock())
    repo.db.cursor.execute.side_effect = RuntimeError("db down")
    with pytest.raises(RuntimeError):
        repo.update_address(47, AddressValues(*DB_ROW), dry_run=False)
    connection.rollback.assert_called_once()
    connection.commit.assert_not_called()


def test_address_sync_write_enabled_needs_explicit_true():
    """Writes need write_enabled = true (boolean); missing section, false or the string "true"
    keep the dry-run mode."""
    assert address_sync.write_enabled({}) is False
    assert address_sync.write_enabled({"address_sync": {"write_enabled": "true"}}) is False
    assert address_sync.write_enabled({"address_sync": {"write_enabled": False}}) is False
    assert address_sync.write_enabled({"address_sync": {"write_enabled": True}}) is True


def test_address_sync_plan_update(msg_root):
    """With a wz_id the preview reads the record and lists only the changed fields
    (old -> new); an identical record yields action "none"."""
    rel = _invoice_message(ADDRESS)
    repo, _ = _repo(FakeCursor(select_rows=[DB_ROW]))
    plan = address_sync.plan_sync(repo, rel, _sync_cfg())
    assert (plan.action, plan.wz_id, plan.write_enabled) == ("update", 47, False)
    assert [(c.field, c.old, c.new) for c in plan.changes] == [
        ("street", "Teststraße 1", "Teststraße 2")]

    same = dict(ADDRESS, street="Teststraße 1")
    rel2 = _invoice_message(same, name="Gleich")
    assert address_sync.plan_sync(repo, rel2, _sync_cfg()).action == "none"


def test_address_sync_plan_empty_fields_overwrite(msg_root):
    """Empty or missing fields overwrite existing values with "" (agreed behaviour)."""
    address = {k: v for k, v in ADDRESS.items() if k != "city"} | {"street": ""}
    rel = _invoice_message(address)
    repo, _ = _repo(FakeCursor(select_rows=[DB_ROW]))
    plan = address_sync.plan_sync(repo, rel, _sync_cfg())
    assert [(c.field, c.new) for c in plan.changes] == [("street", ""), ("city", "")]


def test_address_sync_plan_insert(msg_root):
    """Without (or with an empty) wz_id the preview is an insert of all fields, without any
    database access."""
    rel = _invoice_message(dict(ADDRESS, wz_id=""))
    cursor = FakeCursor()
    repo, _ = _repo(cursor)
    plan = address_sync.plan_sync(repo, rel, _sync_cfg())
    assert plan.action == "insert" and plan.wz_id is None
    assert [(c.field, c.old) for c in plan.changes][:2] == [("name", None), ("first_name", None)]
    assert cursor.executed == []


def test_address_sync_plan_errors(msg_root):
    """Errors: no address object, unknown or invalid wz_id, values exceeding the column
    length (adresse_plz is varchar(10)), and no name at all."""
    repo, _ = _repo(FakeCursor(select_rows=[]))
    cfg = _sync_cfg()

    def codes(address, name):
        plan = address_sync.plan_sync(repo, _invoice_message(address, name=name), cfg)
        assert plan.action == "error"
        return [(e.code, e.params) for e in plan.errors]

    assert codes(None, "a") == [("no_address", {})]
    assert codes(ADDRESS, "b") == [("not_found", {"wz_id": 47})]
    assert codes(dict(ADDRESS, wz_id="abc"), "c") == [("invalid_wz_id", {"wz_id": "abc"})]
    assert codes(dict(ADDRESS, wz_id="", zip="12345678901"), "d") == [
        ("too_long", {"field": "zip", "max": 10})]
    assert codes({"wz_id": "", "street": "x"}, "e") == [("no_name", {})]


def test_address_sync_execute_dry_run(msg_root, sent_mails):
    """By default (write_enabled false) executing writes nothing, doesn't mark the message as
    transferred, and sends a test-marked summary mail with the wz_id and the change."""
    rel = _invoice_message(ADDRESS)
    cursor = FakeCursor(select_rows=[DB_ROW])
    repo, connection = _repo(cursor)
    result = address_sync.execute_sync(repo, rel, _sync_cfg())

    assert (result.success, result.action, result.wz_id, result.executed) == (
        True, "update", 47, False)
    assert cursor.writes() == []
    connection.commit.assert_not_called()
    assert messages.get_message(rel).actions[0].state == {}
    assert result.mail_sent is True
    mail = sent_mails[0]
    assert mail["from"] == SYNC_ACCOUNT and mail["to"] == ["office@example.org"]
    assert mail["subject"].startswith("[TESTMODUS] Wiffzack-Adresse aktualisiert: wz_id 47")
    assert 'Straße: "Teststraße 1" -> "Teststraße 2"' in mail["body"]
    assert "Würde ausführen:" in mail["body"] and "WHERE adresse_id = 47" in mail["body"]


def test_address_sync_execute_insert_enabled(msg_root, sent_mails):
    """With writes enabled an insert stores the new wz_id in the message's action state;
    a second execution is refused as "done" without writing again (no duplicates)."""
    rel = _invoice_message(dict(ADDRESS, wz_id=None))
    cursor = FakeCursor(insert_id=815)
    repo, connection = _repo(cursor)
    result = address_sync.execute_sync(repo, rel, _sync_cfg(write_enabled=True))
    assert (result.success, result.action, result.wz_id, result.executed) == (
        True, "insert", 815, True)
    assert len(cursor.writes()) == 1
    state = messages.get_message(rel).actions[0].state
    assert state["address_transfer"]["wz_id"] == 815
    assert sent_mails[0]["subject"] == (
        "Wiffzack-Adresse angelegt: wz_id 815 – Musterverein für Testkultur")

    again = address_sync.execute_sync(repo, rel, _sync_cfg(write_enabled=True))
    assert (again.action, again.wz_id, again.executed) == ("done", 815, False)
    assert len(cursor.writes()) == 1
    assert len(sent_mails) == 1


def test_address_sync_execute_error_mail(msg_root, sent_mails):
    """An unknown wz_id aborts without writing and the summary mail reports the error."""
    rel = _invoice_message(dict(ADDRESS, wz_id="999"))
    cursor = FakeCursor(select_rows=[])
    repo, _ = _repo(cursor)
    result = address_sync.execute_sync(repo, rel, _sync_cfg(write_enabled=True))
    assert result.success is False and result.errors[0].code == "not_found"
    assert cursor.writes() == []
    assert sent_mails[0]["subject"].startswith("FEHLER bei Wiffzack-Adresse: wz_id 999")
    assert "keine Adresse mit wz_id 999" in sent_mails[0]["body"]


def test_address_sync_mail_problems_dont_fail(msg_root, monkeypatch):
    """Missing recipients or a failing SMTP server are reported in the result but don't turn a
    successful transfer into a failure."""
    rel = _invoice_message(ADDRESS)
    repo, _ = _repo(FakeCursor(select_rows=[DB_ROW]))
    result = address_sync.execute_sync(repo, rel, _sync_cfg(recipients=()))
    assert (result.success, result.mail_sent, result.mail_error) == (True, False, "no_recipients")

    def boom(*args):
        raise OSError("smtp down")
    monkeypatch.setattr(mail_import, "send_mail", boom)
    result = address_sync.execute_sync(repo, rel, _sync_cfg())
    assert (result.success, result.mail_sent, result.mail_error) == (True, False, "smtp down")


def test_api_address_sync_preview_and_execute(monkeypatch):
    """The preview endpoint (GET) and execute endpoint (POST only) pass the nested message
    path and return the plan/result; a missing message gives success False."""
    calls = []
    monkeypatch.setattr(server, "get_db", lambda: MagicMock())
    monkeypatch.setattr(server.address_sync, "plan_sync", lambda repo, path, cfg:
                        calls.append(("plan", path)) or address_sync.SyncPlan("update", wz_id=47))
    monkeypatch.setattr(server.address_sync, "execute_sync", lambda repo, path, cfg:
                        calls.append(("exec", path)) or address_sync.SyncResult(
                            success=True, action="update", wz_id=47, executed=False))
    with server.app.test_client() as client:
        preview = client.get("/api/address_sync/preview/1st_floor/R/R.txt").get_json()
        assert preview["success"] is True and preview["data"]["wz_id"] == 47
        # a GET must never execute (it falls through to the Vue catch-all route)
        client.get("/api/address_sync/execute/1st_floor/R/R.txt")
        assert calls == [("plan", "1st_floor/R/R.txt")]
        executed = client.post("/api/address_sync/execute/1st_floor/R/R.txt").get_json()
        assert executed["data"]["action"] == "update"
    assert calls == [("plan", "1st_floor/R/R.txt"), ("exec", "1st_floor/R/R.txt")]

    def missing(repo, path, cfg):
        raise FileNotFoundError(path)
    monkeypatch.setattr(server.address_sync, "plan_sync", missing)
    with server.app.test_client() as client:
        assert client.get("/api/address_sync/preview/x/y.txt").get_json()["success"] is False


def test_messages_action_state_roundtrip(msg_root):
    """set_action_state persists per-action state in .message.json (keeping other metadata),
    get_message exposes it on the action and get_meta returns the metadata."""
    rel = _invoice_message(ADDRESS)
    messages.set_action_state(rel, "invoice_info", {"address_transfer": {"wz_id": 1}})
    assert messages.get_message(rel).actions[0].state == {"address_transfer": {"wz_id": 1}}
    assert messages.get_meta(rel)["account"] == SYNC_ACCOUNT


def test_send_mail_uses_account_smtp(monkeypatch):
    """send_mail connects to the account's SMTP server (SSL by default, defaulting to the IMAP
    host and port 465), logs in with the account credentials and sends from its address."""
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout, context):
            sent.update(host=host, port=port)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, password):
            sent.update(user=user, password=password)

        def send_message(self, msg):
            sent.update(sender=msg["From"], to=msg["To"], subject=msg["Subject"])
    monkeypatch.setattr(mail_import.smtplib, "SMTP_SSL", FakeSMTP)
    account = mail_import.load_accounts(_sync_cfg())[0]
    mail_import.send_mail(account, ["a@x.at", "b@x.at"], "Betreff", "Text")
    assert sent == {"host": "imap.x", "port": 465, "user": SYNC_ACCOUNT, "password": "pw",
                    "sender": SYNC_ACCOUNT, "to": "a@x.at, b@x.at", "subject": "Betreff"}


def test_build_mail_insert_dry_run():
    """A dry-run insert has no wz_id yet; the mail says it is only assigned on the real insert."""
    result = address_sync.SyncResult(success=True, action="insert", wz_id=None, executed=False,
                                     changes=[address_sync.FieldChange("name", None, "X")])
    data = {"event": "blonde", "invoice_data": {"address": {"name": "X"}}}
    subject, body = address_sync.build_mail("a/b.txt", result, data, {})
    assert subject == ("[TESTMODUS] Wiffzack-Adresse angelegt: "
                       "wz_id (wird erst beim echten Anlegen vergeben) – X")
    assert 'Firma: "X"' in body

# endregion


def test_api_get_invoice_type(monkeypatch):
    app = server.app
    # Create a mock database object with a get_invoice_type method

    class MockDB:
        def get_invoice_type(self, id=None):
            return [
                (1, "A", "Barverkauf", 100, True, False, 10, True),
                (2, "B", "Rechnung", 200, False, True, 20, False),
            ]
    # Patch get_db to return our mock database
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/invoice_type")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert "data" in data
        assert isinstance(data["data"], list)
        assert len(data["data"]) >= 2
        ids = [row[0] for row in data["data"]]
        assert 1 in ids
        assert 2 in ids


def test_api_get_invoice_html(monkeypatch):
    app = server.app
    # Patch subprocess.Popen to simulate print_service.py output

    class DummyProcess:
        def __init__(self):
            self.returncode = 0

        def communicate(self, input=None, timeout=None):
            return ("<html><body>Invoice 123</body></html>", "")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            pass
    monkeypatch.setattr("subprocess.Popen", lambda *a, **kw: DummyProcess())
    with app.test_client() as client:
        resp = client.get("/api/invoice/html/123",
                          headers={"Accept": "text/html"})
        assert resp.status_code == 200
        print(resp.data)
        assert resp.is_json is False
        assert resp.mimetype == "text/html"
        assert b"<html><body>Invoice 123</body></html>" in resp.data


def test_api_print_invoice(monkeypatch):
    app = server.app
    # Patch subprocess.Popen to simulate print_service.py process

    class DummyProcess:
        def __init__(self):
            self.stdin = io.StringIO()
            self.returncode = 0

        def communicate(self, input=None, timeout=None):
            return ("", "")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            pass
    monkeypatch.setattr("subprocess.Popen", lambda *a, **kw: DummyProcess())
    with app.test_client() as client:
        resp = client.get("/api/invoice/print/123")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert "Print job dispatched" in data["message"]


def test_api_get_invoice_list(monkeypatch):
    app = server.app
    # Mock DB with get_invoice_list method

    class MockDB:
        def get_invoice_list(self, waiter=None, invoice_type=None):
            if waiter == "bob":
                return [
                    (2, "B200", "2024-01-02T13:00:00", "T2", "bob")
                ]
            return [
                (1, "A100", "2024-01-01T12:00:00", "T1", "alice"),
                (2, "B200", "2024-01-02T13:00:00", "T2", "bob"),
            ]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        # Test all invoices
        resp = client.get("/api/invoice/list")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert any(row[4] == "alice" for row in data["data"])
        assert any(row[4] == "bob" for row in data["data"])
        # Test filtered by waiter
        resp2 = client.get("/api/invoice/list/bob")
        assert resp2.status_code == 200
        assert resp2.is_json
        data2 = resp2.get_json()
        assert data2["success"] is True
        assert len(data2["data"]) == 1
        assert data2["data"] == [
            [2, "B200", "2024-01-02T13:00:00", "T2", "bob"]]
        # TODO: Test filtered by invoice type. Therefore the it's necessary that the query returns the invoice_type too


def test_api_get_invoices_without_daily_closing(monkeypatch):
    app = server.app
    mock_invoices = [
        (1, 'INV-001', '2024-01-01T10:00:00', 'waiter1', None),
        (2, 'INV-002', '2024-01-01T11:00:00', 'waiter2', None),
    ]

    class MockDB:
        def get_invoices_without_daily_closing(self, hours=12):
            return mock_invoices

    monkeypatch.setattr(server, "get_db", lambda: MockDB())

    with app.test_client() as client:
        resp = client.get("/api/invoice/without_daily_closing")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["data"] == [list(item) for item in mock_invoices]


def test_api_get_invoices_without_daily_closing_count(monkeypatch):
    app = server.app

    # Mock DB that can return different values
    class MockDB:
        def __init__(self, return_value):
            self._return_value = return_value

        def get_invoices_without_daily_closing(self, hours=12):
            return self._return_value

    # Test with some invoices
    monkeypatch.setattr(server, "get_db", lambda: MockDB([(1,), (2,), (3,)]))
    with app.test_client() as client:
        resp = client.get("/api/invoice/without_daily_closing_count")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["data"]["count"] == 3

    # Test with zero invoices (empty list)
    monkeypatch.setattr(server, "get_db", lambda: MockDB([]))
    with app.test_client() as client:
        resp_zero = client.get("/api/invoice/without_daily_closing_count")
        assert resp_zero.status_code == 200
        data_zero = resp_zero.get_json()
        assert data_zero["success"] is True
        assert data_zero["data"]["count"] == 0

    # Test with None from DB to ensure `or []` logic works
    monkeypatch.setattr(server, "get_db", lambda: MockDB(None))
    with app.test_client() as client:
        resp_none = client.get("/api/invoice/without_daily_closing_count")
        assert resp_none.status_code == 200
        data_none = resp_none.get_json()
        assert data_none["success"] is True
        assert data_none["data"]["count"] == 0


def test_api_set_init_inventory(monkeypatch):
    app = server.app
    # Mock DB

    class MockDB:
        def get_storage_name(self, storage_id):
            return [("TestStorage",)]

        def get_article(self, id):
            return [(id, f"Article{id}")]

        def update_storage(self, sm, absolute=False):
            # Just record the call for assertion if needed
            self.last_update = (sm, absolute)
    mock_db = MockDB()
    monkeypatch.setattr(server, "get_db", lambda: mock_db)
    # Patch config
    server.config["server"] = {"init_stock_directory": ""}
    # Patch open to simulate CSV file
    fake_csv = io.StringIO("article_id;amount\n1;10\n2;20\n")
    monkeypatch.setattr("builtins.open", lambda *a, **kw: fake_csv)
    # Patch csv.DictReader to read from our fake file
    orig_dict_reader = __import__("csv").DictReader

    def fake_dict_reader(file, delimiter=None):
        return orig_dict_reader(file, delimiter=delimiter)
    monkeypatch.setattr(server.csv, "DictReader", fake_dict_reader)
    with app.test_client() as client:
        resp = client.get("/api/set_init_inventory/storage/42")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True


def test_api_get_config(monkeypatch):
    app = server.app
    # Patch config to provide terminal_config
    server.config["terminal_config"] = {
        "foo": {"setting": 1},
        "bar": {"setting": 2}
    }
    with app.test_client() as client:
        # Test without terminal_id
        resp = client.get("/api/get_config")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert data["config"] == server.config["terminal_config"]
        # Test with terminal_id
        resp2 = client.get("/api/get_config/foo")
        assert resp2.status_code == 200
        assert resp2.is_json
        data2 = resp2.get_json()
        assert data2["success"] is True
        assert data2["config"] == {"setting": 1}
        # Test with missing terminal_id
        resp3 = client.get("/api/get_config/doesnotexist")
        assert resp3.status_code == 200
        assert resp3.is_json
        data3 = resp3.get_json()
        assert data3["success"] is False


def test_api_get_storage_name(monkeypatch):
    app = server.app
    # Mock DB with get_storage_name method

    class MockDB:
        def get_storage_name(self, storage_id):
            return [("TestStorage",)]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/get_storage_name/42")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        # Should match the mock return value
        assert data["data"] == [["TestStorage"]]


def test_api_get_articles_in_storage(monkeypatch):
    app = server.app
    # Mock DB with get_articles_in_storage method

    class MockDB:
        def get_articles_in_storage(self, storage_id, article_group_id=None, show_not_in_stock=False):
            # Return different data based on params for coverage
            if article_group_id is not None:
                return [(1, "Beer", 10.0), (2, "Wine", 5.0)]
            if show_not_in_stock:
                return [(3, "Juice", 0.0)]
            return [(1, "Beer", 10.0), (2, "Wine", 5.0), (3, "Juice", 0.0)]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        # Basic call
        resp = client.get("/api/get_articles_in_storage/42")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert any(row[1] == "Beer" for row in data["data"])
        # With article_group_id
        resp2 = client.get("/api/get_articles_in_storage/42/article_group/7")
        assert resp2.status_code == 200
        assert resp2.is_json
        data2 = resp2.get_json()
        assert data2["success"] is True
        assert any(row[1] == "Wine" for row in data2["data"])
        assert any(row[1] == "Beer" for row in data2["data"])
        assert not any(row[1] == "Juice" for row in data2["data"])
        # With show_not_in_stock
        resp3 = client.get(
            "/api/get_articles_in_storage/42?show_not_in_stock=1")
        assert resp3.status_code == 200
        assert resp3.is_json
        data3 = resp3.get_json()
        assert data3["success"] is True
        assert any(row[1] == "Juice" for row in data3["data"])


def test_api_empty_storage(monkeypatch):
    app = server.app
    called = {}

    class MockDB:
        def empty_storage(self, storage_id):
            called["storage_id"] = storage_id
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/empty_storage/99")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert called["storage_id"] == 99


def test_api_update_storage(monkeypatch):
    app = server.app
    called = {"add": [], "withdraw": []}

    class MockDB:
        def get_storage_name(self, storage_id):
            return [(f"Storage{storage_id}",)]

        def add_article_to_storage(self, sm, absolute=False):
            called["add"].append((sm, absolute))

        def withdraw_article_from_storage(self, sm, absolute=False):
            called["withdraw"].append((sm, absolute))
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    # Minimal valid article dict
    articles = {
        "a": {"id": 1, "name": "Beer", "amount": 5},
        "b": {"id": 2, "name": "Wine", "amount": 3}
    }
    with app.test_client() as client:
        # Test 'to' route
        resp = client.post("/api/update_storage/to/10", json=articles)
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert len(called["add"]) == 2
        # Test 'from' route
        called["add"].clear()
        called["withdraw"].clear()
        resp2 = client.post("/api/update_storage/from/20", json=articles)
        assert resp2.status_code == 200
        assert resp2.is_json
        data2 = resp2.get_json()
        assert data2["success"] is True
        assert len(called["withdraw"]) == 2
        # Test 'from/to' route with absolute
        called["add"].clear()
        called["withdraw"].clear()
        resp3 = client.post(
            "/api/update_storage/from/20/to/10?method=absolute", json=articles)
        assert resp3.status_code == 200
        assert resp3.is_json
        data3 = resp3.get_json()
        assert data3["success"] is True
        assert len(called["add"]) == 2
        assert len(called["withdraw"]) == 2
        # Test missing articles (should fail)
        resp4 = client.post("/api/update_storage/to/10", json={})
        assert resp4.status_code == 200
        assert resp4.is_json
        data4 = resp4.get_json()
        assert data4["success"] is False
        resp5 = client.post("/api/update_storage/to/10", json=None)
        # Unsupported Media Type because server refuses to accept
        # the request because the payload format is in an unsupported format.
        assert resp5.status_code == 415


def test_api_set_article_amount_in_storage(monkeypatch):
    app = server.app
    mock_db_instance = MagicMock()
    monkeypatch.setattr(server, "get_db", lambda: mock_db_instance)

    article_data = {"id": 1, "name": "Test Article", "amount": 100}

    with app.test_client() as client:
        # --- Test Success Case ---
        mock_db_instance.get_storage_name.return_value = [("TestStorage",)]
        mock_db_instance.update_storage.return_value = None  # Simulate success

        resp = client.post(
            "/api/set_article_amount_in_storage/42", json=article_data)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True

        # Verify update_storage was called correctly
        mock_db_instance.update_storage.assert_called_once()
        # call_args is a tuple of (positional_args, keyword_args)
        pos_args, kwargs = mock_db_instance.update_storage.call_args
        sm_arg = pos_args[0]
        assert sm_arg.storage_id == 42
        assert sm_arg.article.id == 1
        assert sm_arg.amount == 100
        assert kwargs['absolute'] is True

        # --- Test Invalid Storage ID ---
        mock_db_instance.reset_mock()
        mock_db_instance.get_storage_name.return_value = None  # Simulate not found

        resp_fail_storage = client.post(
            "/api/set_article_amount_in_storage/99", json=article_data)

        assert resp_fail_storage.status_code == 200
        data_fail_storage = resp_fail_storage.get_json()
        assert data_fail_storage["success"] is False
        assert "Invalid storage ID" in data_fail_storage["message"]
        mock_db_instance.update_storage.assert_not_called()

        # --- Test Invalid JSON payload ---
        resp_fail_json = client.post(
            "/api/set_article_amount_in_storage/42", json={"id": 1})

        assert resp_fail_json.status_code == 200
        data_fail_json = resp_fail_json.get_json()
        assert data_fail_json["success"] is False
        assert "Invalid article data" in data_fail_json["message"]


def test_api_get_article_by_group(monkeypatch):
    app = server.app

    class MockDB:
        def get_storage_articles_by_group(self, group):
            return [(1, "Beer"), (2, "Wine")]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/storage_article_by_group/5")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert any(row[1] == "Beer" for row in data["data"])
        assert any(row[1] == "Wine" for row in data["data"])


def test_api_get_storage_article_groups(monkeypatch):
    app = server.app

    class MockDB:
        def get_all_storage_article_groups(self):
            return [(1, "Drinks"), (2, "Snacks")]

        def get_article_groups_in_storage(self, storage_id):
            return [(3, "Specials")]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        # No storage_id
        resp = client.get("/api/storage_article_groups")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert any(row[1] == "Drinks" for row in data["data"])
        assert any(row[1] == "Snacks" for row in data["data"])
        # With storage_id
        resp2 = client.get("/api/storage_article_groups/42")
        assert resp2.status_code == 200
        assert resp2.is_json
        data2 = resp2.get_json()
        assert data2["success"] is True
        assert any(row[1] == "Specials" for row in data2["data"])


def test_api_get_article(monkeypatch):
    app = server.app

    class MockDB:
        def get_article(self, article_id=None):
            if article_id is None:
                return [(1, "Beer"), (2, "Wine")]
            return [(article_id, f"Article{article_id}")]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        # All articles
        resp = client.get("/api/articles")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert any(row[1] == "Beer" for row in data["data"])
        # Single article
        resp2 = client.get("/api/articles/7")
        assert resp2.status_code == 200
        assert resp2.is_json
        data2 = resp2.get_json()
        assert data2["success"] is True
        assert data2["data"] == [[7, "Article7"]]


def test_api_get_articles(monkeypatch):
    app = server.app

    class MockDB:
        def execute_query(self, query, params=()):
            return [(1, "Beer", 2.5), (2, "Wine", 3.0)]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/artikel")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert any(row[1] == "Beer" for row in data["data"])
        assert any(row[2] == 3.0 for row in data["data"])


def test_api_get_wardrobe_sales(monkeypatch):
    app = server.app

    class MockDB:
        def get_wardrobe_sales(self):
            return [("waiter1", "A-1", 10.0, False)]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/wardrobe_sales")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert data["data"] == [["waiter1", "A-1", 10.0, False]]


def test_api_get_latest_tallied_articles(monkeypatch):
    app = server.app

    class MockDB:
        def get_latest_tallied_articles(self, client):
            return [("waiter1", 2, "Beer"), ("waiter2", 1, "Wine")]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/waiter/latest_tallied_articles")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert len(data["data"]) == 2
        assert any(row[2] == "Beer" for row in data["data"])


def test_api_get_tallied_articles(monkeypatch):
    app = server.app

    class MockDB:
        def get_tallied_articles(self, client):
            return [(3, "Beer"), (1, "Wine")]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/waiter/tallied_articles")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert len(data["data"]) == 2
        assert any(row[1] == "Beer" for row in data["data"])


def test_api_get_sales(monkeypatch):
    app = server.app

    class MockDB:
        def get_client_sales(self, client):
            return [(client, 123.45)]
    monkeypatch.setattr(server, "get_db", lambda: MockDB())
    with app.test_client() as client:
        resp = client.get("/api/waiter/sales")
        assert resp.status_code == 200
        assert resp.is_json
        data = resp.get_json()
        assert data["success"] is True
        assert data["data"] == [["waiter", 123.45]]


def test_get_db_creates_and_reuses_db(monkeypatch):
    app = server.app
    # Patch Database and connect_to_database
    mock_db_instance = MagicMock()
    mock_connect = MagicMock()
    monkeypatch.setattr(server, "Database", lambda: mock_db_instance)
    mock_db_instance.connect_to_database = mock_connect
    # Patch config to have all keys
    monkeypatch.setattr(server, "config", {
        "database": {
            "server": "s", "username": "u", "password": "p", "database": "d"
        }
    })
    with app.app_context():
        # Should create and connect
        db1 = server.get_db()
        assert db1 is mock_db_instance
        mock_connect.assert_called_once()
        # Should reuse the same db
        db2 = server.get_db()
        assert db2 is db1
        # connect_to_database should not be called again
        assert mock_connect.call_count == 1


def test_get_db_missing_config(monkeypatch):
    app = server.app
    # Patch Database
    monkeypatch.setattr(server, "Database", lambda: MagicMock())
    # Patch config to be missing a key
    monkeypatch.setattr(server, "config", {"database": {"server": "s"}})
    with app.app_context():
        with pytest.raises(KeyError):
            server.get_db()


def test_get_db_connect_exception(monkeypatch):
    app = server.app
    # Patch Database
    mock_db_instance = MagicMock()

    def fail_connect(*a, **kw):
        raise RuntimeError("fail connect")
    mock_db_instance.connect_to_database = fail_connect
    monkeypatch.setattr(server, "Database", lambda: mock_db_instance)
    monkeypatch.setattr(server, "config", {
        "database": {
            "server": "s", "username": "u", "password": "p", "database": "d"
        }
    })
    with app.app_context():
        with pytest.raises(RuntimeError):
            server.get_db()


def test_teardown_db_closes(monkeypatch):
    app = server.app
    mock_db = MagicMock()
    with app.app_context():
        from flask import g
        g.db = mock_db
        server.teardown_db(None)
        mock_db.close.assert_called_once()
        # g.db should be removed
        assert "db" not in g


def test_teardown_db_no_db():
    app = server.app
    with app.app_context():
        from flask import g
        # No db in g
        server.teardown_db(None)  # Should not raise


# region Checklist Tests

@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_get_checklist_masters(monkeypatch):
    app = server.app
    mock_masters = [
        checklist.ChecklistMaster(id=1, name="Morning", category="Daily"),
        checklist.ChecklistMaster(id=2, name="Evening", category="Daily")
    ]
    monkeypatch.setattr(
        server.checklist, "get_all_checklist_masters", lambda db: mock_masters)
    with app.test_client() as client:
        resp = client.get("/api/checklist/master/list")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert len(data["data"]) == 2
        assert data["data"][0]['name'] == "Morning"


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_create_checklist_master(monkeypatch):
    app = server.app
    mock_master = checklist.ChecklistMaster(id=3, name="New", category="Test")
    monkeypatch.setattr(
        server.checklist, "create_checklist_master", lambda db, name, cat: mock_master)
    with app.test_client() as client:
        resp = client.post("/api/checklist/master/new",
                           json={"name": "New", "category": "Test"})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["data"]["id"] == 3
        assert data["data"]["name"] == "New"


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_update_checklist_master(monkeypatch):
    app = server.app
    # The function doesn't return anything, so we just need to check it's called
    mock_update = MagicMock()
    monkeypatch.setattr(
        server.checklist, "update_checklist_master", mock_update)
    with app.test_client() as client:
        resp = client.post("/api/checklist/master/update/1",
                           json={"name": "Updated", "category": "Daily"})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        mock_update.assert_called_once()
        # Check that the arguments passed to the mock are correct
        call_args = mock_update.call_args[0]
        assert isinstance(call_args[1], checklist.ChecklistMaster)
        assert call_args[1].id == 1
        assert call_args[1].name == "Updated"


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_delete_checklist_master(monkeypatch):
    app = server.app
    mock_delete = MagicMock()
    monkeypatch.setattr(
        server.checklist, "delete_checklist_master", mock_delete)
    with app.test_client() as client:
        resp = client.get("/api/checklist/master/delete/1")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        mock_delete.assert_called_once_with(ANY, 1)


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_get_questions_for_master(monkeypatch):
    app = server.app
    mock_questions = [
        checklist.ChecklistQuestion(id=1, text="Q1", order=1, master_id=1),
        checklist.ChecklistQuestion(id=2, text="Q2", order=2, master_id=1)
    ]
    monkeypatch.setattr(server.checklist, "get_questions_for_master",
                        lambda db, master_id: mock_questions)
    with app.test_client() as client:
        resp = client.get("/api/checklist/master/1/questions")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert len(data["data"]) == 2
        assert data["data"][0]['text'] == "Q1"


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_update_checklist_question(monkeypatch):
    app = server.app
    mock_update = MagicMock()
    monkeypatch.setattr(
        server.checklist, "update_checklist_question", mock_update)
    with app.test_client() as client:
        question_data = {"text": "Updated Q", "order": 1, "master_id": 1}
        resp = client.post(
            "/api/checklist/question/update/1", json=question_data)
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        mock_update.assert_called_once()
        call_args = mock_update.call_args[0]
        assert isinstance(call_args[1], checklist.ChecklistQuestion)
        assert call_args[1].id == 1
        assert call_args[1].text == "Updated Q"


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_create_checklist_from_master(monkeypatch):
    app = server.app
    mock_create = MagicMock()
    monkeypatch.setattr(
        server.checklist, "create_checklist_from_master", mock_create)
    with app.test_client() as client:
        resp = client.get("/api/checklist/new_from_master/1")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        mock_create.assert_called_once_with(ANY, 1)


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_get_latest_checklist(monkeypatch):
    app = server.app
    mock_checklist = checklist.Checklist(
        id=1, datum=None, completed=False, master_name="Morning")
    monkeypatch.setattr(server.checklist, "get_latest_checklist",
                        lambda db, master_id, expiry, closed: mock_checklist)
    with app.test_client() as client:
        resp = client.get("/api/checklist/latest/1")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["data"]["id"] == 1
        assert data["data"]["master_name"] == "Morning"


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_get_latest_checklist_none(monkeypatch):
    app = server.app
    monkeypatch.setattr(
        server.checklist, "get_latest_checklist", lambda db, master_id, expiry, closed: None)
    with app.test_client() as client:
        resp = client.get("/api/checklist/latest/1")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is False


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_get_checklist_answers(monkeypatch):
    app = server.app
    mock_answers = [
        checklist.ChecklistAnswer(
            id=1, checklist_id=1, question_text="Q1", choice=True),
        checklist.ChecklistAnswer(
            id=2, checklist_id=1, question_text="Q2", choice=None)
    ]
    monkeypatch.setattr(
        server.checklist, "get_answers_for_checklist", lambda db, chk_id: mock_answers)
    with app.test_client() as client:
        resp = client.get("/api/checklist/answers/1")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert len(data["data"]) == 2
        assert data["data"][0]["choice"] is True
        assert data["data"][1]["choice"] is None


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_update_checklist_answer(monkeypatch):
    app = server.app
    mock_update = MagicMock()
    monkeypatch.setattr(
        server.checklist, "update_checklist_answer", mock_update)
    with app.test_client() as client:
        answer_data = {"choice": False,
                       "question_text": "Q1", "checklist_id": 1}
        resp = client.post("/api/checklist/answer/update/1", json=answer_data)
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        mock_update.assert_called_once()
        call_args = mock_update.call_args[0]
        assert isinstance(call_args[1], checklist.ChecklistAnswer)
        assert call_args[1].id == 1
        assert call_args[1].choice is False


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_close_checklist(monkeypatch):
    app = server.app
    mock_close = MagicMock()
    monkeypatch.setattr(server.checklist, "close_checklist", mock_close)
    with app.test_client() as client:
        resp = client.get("/api/checklist/close/1")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        mock_close.assert_called_once_with(ANY, 1)


@pytest.fixture()
def mock_db_for_checklist_tests(monkeypatch):
    """
    Automatically mock get_db for all checklist tests to avoid real DB connection.
    The mock DB object has a `connection` attribute which is also a mock,
    so `get_db().connection` works as expected in the route handlers.
    """
    mock_db_instance = MagicMock()
    mock_db_instance.connection = MagicMock()
    monkeypatch.setattr(server, "get_db", lambda: mock_db_instance)


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_get_checklist_history(monkeypatch):
    app = server.app
    mock_history = [
        checklist.Checklist(id=1, datum="2023-01-01T10:00:00",
                            completed=True, master_name="Daily Morning"),
        checklist.Checklist(id=2, datum="2023-01-02T10:00:00",
                            completed=False, master_name="Daily Morning")
    ]
    monkeypatch.setattr(
        server.checklist, "get_checklist_history", lambda db, master_id: mock_history)
    with app.test_client() as client:
        resp = client.get("/api/checklist/history/123")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert len(data["data"]) == 2
        assert data["data"][0]["id"] == 1
        assert data["data"][0]["master_name"] == "Daily Morning"
        assert data["data"][1]["id"] == 2
        assert data["data"][1]["completed"] is False

# endregion Checklist Tests


@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_get_latest_by_category_succeeds_if_one_is_closed(monkeypatch):
    """
    Tests that the endpoint returns success: true if at least one checklist
    for a category has been closed, and success: false if none are closed.
    """
    app = server.app

    # 1. Simulate that NO checklists have been recently closed.
    monkeypatch.setattr(
        server.checklist, "get_latest_closed_checklists_by_category", lambda db, cat, exp: [])

    with app.test_client() as client:
        # The API should report failure because no checklists are closed.
        resp = client.get("/api/checklist/latest/by_category/bar")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is False

        # 2. Now, simulate that AT LEAST ONE checklist is closed.
        mock_closed_checklists = [
            checklist.Checklist(id=101, datum=None,
                                completed=True, master_name="Morning")
        ]
        monkeypatch.setattr(
            server.checklist, "get_latest_closed_checklists_by_category", lambda db, cat, exp: mock_closed_checklists)

        resp2 = client.get("/api/checklist/latest/by_category/bar")
        data2 = resp2.get_json()
        assert data2["success"] is True
        assert len(data2["data"]) == 1


# region Document printing


@pytest.fixture
def spool_dir(tmp_path, monkeypatch):
    """Spool root in a temp folder; templates are read from the real print_templates/."""
    spool = tmp_path / "spool"
    monkeypatch.setattr(document_print, "SPOOLDIR", spool)
    return spool


def _invoice_info_message(root):
    """invoice_info message with an invoice address, a priced and a text item."""
    data = {"date": "Mi. 18.11.2026", "time": "23:00", "event": "Blonde & Friends",
            "invoice_data": {
                "payment": "Bar", "total_brutto": 1956,
                "items": [{"item": "Miete+AKM", "netto": 1630, "brutto": 1956},
                          {"item": "Security", "text": "stunden"}],
                "address": ADDRESS},
            "organizer_data": {"name": "Veranstalter GmbH"}}
    return messages.create_message(
        "1st_floor", "Rechnungsinfo", "body", {},
        {"invoice_info.json": pyjson.dumps(data).encode()})


def test_document_columns():
    """columns() right-aligns the right part to the line width; a too long left part is
    wrapped at a space so the amount stays on the last line of the item."""
    assert document_print.columns("A", "1,00", width=10) == "A     1,00"
    assert document_print.columns("only left", width=10) == "only left"
    assert document_print.columns("long item name", "9,99", width=12) == "long item\nname    9,99"


def test_document_money():
    """money() formats numbers (also numeric strings) Austrian style with "EUR" (the printers
    can't print the euro sign); text and empty values are passed through unchanged."""
    assert document_print.money(1956) == "EUR 1.956,00"
    assert document_print.money("12.5") == "EUR 12,50"
    assert document_print.money("stunden") == "stunden"
    assert document_print.money(None) == ""


def test_document_invoice_info_render(msg_root):
    """The invoice_info document shows the invoice address (instead of the organizer), the
    items with formatted price or text and the total; data values are HTML-escaped and
    the ESC/POS output ends with a paper cut."""
    rel = _invoice_info_message(msg_root)
    context = document_print.DOCUMENTS["invoice_info"].build_context({"message_path": rel})
    html = document_print.render_document("invoice_info", context, "html").decode("iso-8859-1")
    assert "Blonde &amp; Friends" in html
    assert "Musterverein für Testkultur" in html and "Veranstalter GmbH" not in html
    assert document_print.columns("Miete+AKM", "EUR 1.956,00") in html
    assert document_print.columns("Security", "stunden") in html

    escpos = document_print.render_document("invoice_info", context)
    assert b"Blonde & Friends" in escpos and b"Miete+AKM" in escpos
    assert escpos.endswith(b"\x1dV\x00")  # full cut


def test_document_print_writes_spool_file(msg_root, spool_dir):
    """print_document spools to spool/<terminal>/<document>_<timestamp>; printing twice in
    the same second doesn't overwrite the first file."""
    rel = _invoice_info_message(msg_root)
    first = document_print.print_document("invoice_info", {"message_path": rel}, "bar1")
    second = document_print.print_document("invoice_info", {"message_path": rel}, "bar1")
    assert first.parent == second.parent == spool_dir / "bar1"
    assert first.name.startswith("invoice_info_") and first != second
    assert b"Miete+AKM" in first.read_bytes()


def test_document_print_rejects_bad_names(msg_root, spool_dir):
    """Unknown documents, path-like spool folders/template names and a missing message are
    refused with a DocumentError (nothing is written outside the spool folder)."""
    rel = _invoice_info_message(msg_root)
    cases = [("nope", {"message_path": rel}, "bar1", "unknown_document"),
             ("invoice_info", {"message_path": rel}, "../evil", "invalid_spool_folder"),
             ("invoice_info", {"message_path": "x/y.txt"}, "bar1", "not_found"),
             ("invoice_info", {}, "bar1", "missing_param")]
    for document, params, folder, code in cases:
        with pytest.raises(document_print.DocumentError) as err:
            document_print.print_document(document, params, folder)
        assert err.value.code == code
    with pytest.raises(document_print.DocumentError):
        document_print.render_document("../server", {})
    assert not spool_dir.exists()


def test_api_print_document(msg_root, spool_dir, monkeypatch):
    """POST /api/print/document/<doc> spools the document for a configured terminal; unknown
    terminals (they name the spool folder) and unknown documents give success False, and
    a GET doesn't print (falls through to the Vue catch-all)."""
    monkeypatch.setitem(server.config, "terminal_config", {"bar1": {"name": "bar1"}})
    rel = _invoice_info_message(msg_root)
    with server.app.test_client() as client:
        ok = client.post("/api/print/document/invoice_info",
                         json={"terminal": "bar1", "params": {"message_path": rel}}).get_json()
        assert ok["success"] is True
        assert len(list((spool_dir / "bar1").iterdir())) == 1

        unknown_terminal = client.post("/api/print/document/invoice_info", json={
            "terminal": "bar9", "params": {"message_path": rel}}).get_json()
        assert (unknown_terminal["success"], unknown_terminal["code"]) == \
            (False, "unknown_terminal")
        unknown_doc = client.post("/api/print/document/nope", json={
            "terminal": "bar1", "params": {}}).get_json()
        assert (unknown_doc["success"], unknown_doc["code"]) == (False, "unknown_document")
        assert client.post("/api/print/document/invoice_info").get_json()["success"] is False
        client.get("/api/print/document/invoice_info")
    assert len(list((spool_dir / "bar1").iterdir())) == 1



@pytest.fixture
def documents_dir(tmp_path, monkeypatch):
    """Template root in a temp folder with a documents/ subfolder holding two documents,
    a draft (_-prefixed) and a non-html file."""
    templates = tmp_path / "templates"
    docs = templates / document_print.DOCUMENTS_FOLDER
    docs.mkdir(parents=True)
    page = '<font face="b"><p>{{name}} {{terminal}}</p><hr class="paper_full_cut" /></font>'
    (docs / "Zettel.html").write_text(page.replace("{{name}}", "Zettel"), encoding="utf-8")
    (docs / "Getränke Karte.html").write_text(page.replace("{{name}}", "Karte"),
                                              encoding="utf-8")
    (docs / "_Entwurf.html").write_text(page, encoding="utf-8")
    (docs / "notes.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(document_print, "PRINTTEMPLATESPATH", templates)
    return docs


def test_template_documents_listed(documents_dir):
    """Every *.html in print_templates/documents/ is listed by name (without .html, sorted
    case-insensitively); _-prefixed drafts and other files are not."""
    assert document_print.list_template_documents() == ["Getränke Karte", "Zettel"]


def test_template_documents_missing_folder(tmp_path, monkeypatch):
    """Without a documents/ folder the list is empty instead of an error."""
    monkeypatch.setattr(document_print, "PRINTTEMPLATESPATH", tmp_path)
    assert document_print.list_template_documents() == []


def test_print_template_document_spools(documents_dir, spool_dir):
    """A template document is printed by print_document without params, with the terminal
    in its namespace, and spooled to spool/<terminal>/ under an ASCII file name derived
    from the document name."""
    path = document_print.print_document("Getränke Karte", {}, "bar1")
    assert path.parent == spool_dir / "bar1"
    assert path.name.startswith("Getranke_Karte_")
    assert b"Karte bar1" in path.read_bytes()


def test_print_template_document_only_listed_names(documents_dir, spool_dir):
    """Only listed documents can be printed: drafts, other files, path tricks and unknown
    names are refused with unknown_document and nothing is spooled."""
    for name in ["_Entwurf", "notes", "../documents/Zettel", "Nope"]:
        with pytest.raises(document_print.DocumentError) as err:
            document_print.print_document(name, {}, "bar1")
        assert err.value.code == "unknown_document"
    assert not spool_dir.exists()


def test_testdruck_renders(spool_dir):
    """The shipped Testdruck (real print_templates/documents/) renders without errors and
    contains the dynamic values, the column layout and a paper cut; it guards the parser
    features the test print relies on (fonts, sizes, line spacing, QR code, barcode)."""
    if "Testdruck" not in document_print.list_template_documents():
        pytest.skip("print_templates/documents/Testdruck.html not present")
    data = document_print.print_document("Testdruck", {}, "bar1").read_bytes()
    assert b"Terminal bar1" in data
    assert document_print.columns("Summe", "EUR 1.963,70").encode() in data
    assert b"\x1dk\x024006381333931" in data  # EAN13 barcode
    assert data.endswith(b"\x1dV\x00")  # full cut


def test_api_template_documents(documents_dir, spool_dir, monkeypatch):
    """GET lists the template documents; the shared print endpoint prints one (URL-encoded
    name, no params) for a configured terminal, unknown terminals or documents give success
    False and spool nothing."""
    monkeypatch.setitem(server.config, "terminal_config", {"bar1": {"name": "bar1"}})
    with server.app.test_client() as client:
        listing = client.get("/api/print/template_documents").get_json()
        assert listing == {"success": True, "data": ["Getränke Karte", "Zettel"]}

        ok = client.post("/api/print/document/Getr%C3%A4nke%20Karte",
                         json={"terminal": "bar1"}).get_json()
        assert ok["success"] is True
        assert len(list((spool_dir / "bar1").iterdir())) == 1

        bad_terminal = client.post("/api/print/document/Zettel",
                                   json={"terminal": "bar9"}).get_json()
        assert bad_terminal["code"] == "unknown_terminal"
        bad_doc = client.post("/api/print/document/Nope",
                              json={"terminal": "bar1"}).get_json()
        assert bad_doc["code"] == "unknown_document"
    assert len(list((spool_dir / "bar1").iterdir())) == 1



def test_print_document_basic_values(documents_dir, spool_dir, monkeypatch):
    """Every document gets terminal, date and time of printing; a document's own values of
    the same name win (invoice_info's date is the event date, not the print date)."""
    (documents_dir / "Zeit.html").write_text(
        '<font face="b"><p>{{terminal}}|{{date}}|{{time}}|{{now.year}}</p></font>',
        encoding="utf-8")
    data = document_print.print_document("Zeit", {}, "bar1").read_bytes()
    assert re.search(rb"bar1\|\d\d\.\d\d\.\d{4}\|\d\d:\d\d\|\d{4}", data)

    monkeypatch.setitem(document_print.DOCUMENTS, "Zeit", document_print.DocumentDef(
        template=f"{document_print.DOCUMENTS_FOLDER}/Zeit",
        build_context=lambda params: {"date": "Eventtag"}))
    assert b"|Eventtag|" in document_print.print_document("Zeit", {}, "bar1").read_bytes()


def test_print_document_registered_wins(documents_dir, spool_dir, monkeypatch):
    """A registered document takes precedence over a template document of the same name, so
    a file in documents/ can't replace e.g. invoice_info (which needs its params)."""
    (documents_dir / "invoice_info.html").write_text(
        '<font face="b"><p>Kopie</p></font>', encoding="utf-8")
    with pytest.raises(document_print.DocumentError) as err:
        document_print.print_document("invoice_info", {}, "bar1")
    assert err.value.code == "missing_param"



def test_vertical_table_layout():
    """vertical_table draws a closed box-drawing grid exactly as wide as the line: one band
    per label with its letters stacked top to bottom in the right column, the configured
    number of empty cells, and bands at least as high as their label is long."""
    lines = document_print.vertical_table(
        ["Name", "Bier"], columns=7, heights={"Name": 6}, default_height=2,
        width=42).splitlines()
    assert {len(line) for line in lines} == {42}
    assert lines[0].startswith("┌") and lines[-1].endswith("┘")
    # top border + 6 Name lines + separator + 4 Bier lines (label longer than height 2) + bottom
    assert len(lines) == 1 + 6 + 1 + 4 + 1
    assert lines[7].startswith("├") and lines[7].count("┼") == 7
    assert [line[-4:-1].strip() for line in lines[1:7]] == ["N", "a", "m", "e", "", ""]
    assert [line[-4:-1].strip() for line in lines[8:12]] == ["B", "i", "e", "r"]
    assert lines[1].count("│") == 9  # left border, 7 cells, label column


def test_vertical_table_rotated_labels():
    """With rotate_labels the letters are wrapped in <rot> (HTML-escaped) and padded one space
    less, because a rotated font a character is two columns wide (verified on the TM-T88II:
    otherwise the right border is not flush); empty label rows stay plain spaces."""
    lines = document_print.vertical_table(
        ["Na", "&"], columns=7, heights={"Na": 3}, default_height=1, width=42,
        rotate_labels=True).splitlines()
    assert lines[1].endswith("│  <rot>N</rot> │")
    assert lines[3].endswith("│     │")
    assert lines[5].endswith("│  <rot>&amp;</rot> │")
    for line in lines:
        # visible width: each rotated letter counts two columns
        visible = re.sub(r"<rot>(&amp;|.)</rot>", "xx", line)
        assert len(visible) == 42


def test_vertical_table_too_narrow():
    """More columns than fit in the line width is a template error, not a garbled print."""
    with pytest.raises(ValueError):
        document_print.vertical_table(["A"], columns=30, width=42)


def test_strichliste_renders(spool_dir):
    """The shipped Strichliste prints the date and terminal and the tally grid with tight
    line spacing (ESC 3 24, so the vertical lines join), reset to normal afterwards."""
    if "Strichliste" not in document_print.list_template_documents():
        pytest.skip("print_templates/documents/Strichliste.html not present")
    data = document_print.print_document("Strichliste", {}, "bar1").read_bytes()
    assert b" bar1:" in data
    assert b"\x1b3\x18\xda" in data  # line spacing 24, then the top-left corner
    assert b"\xb3  \x1bV\x01N\x1bV\x00 \xb3" in data  # rotated label letter, box lines upright
    assert data.index(b"\x1b2") > data.index(b"\xd9")  # spacing reset after the grid



def test_escpos_parser_rot_tag():
    """<rot> switches 90 degree character rotation (ESC V 1) on just for its content and off
    (ESC V 0) at its end, also mid-line, so box lines around a rotated letter stay upright."""
    from lib.EscPos.EscPosHTMLParser import EscPosHTMLParser
    parser = EscPosHTMLParser(document_print.PRINTERPROFILE)
    parser.feed('<font face="a"><p>| <rot>N</rot> |</p></font>')
    assert b"| \x1bV\x01N\x1bV\x00 |\n" in parser.output

# endregion


# region shift check ("Dienste ohne Checkliste")
class FakeShiftCheckConnection:
    """Answers the shift check's SELECTs by query content and records every statement."""

    def __init__(self, shifts, checklists, masters):
        self.shifts = shifts
        self.checklists = checklists
        self.masters = masters
        self.queries = []

    def execute_query(self, query, params=()):
        self.queries.append(" ".join(query.split()))
        if "journal_checkpoints" in query:
            return self.shifts
        if "FROM checklists c" in query:
            return self.checklists
        if "FROM checklist_master" in query:
            return self.masters
        raise AssertionError(f"unexpected query: {query}")

    def commit(self):
        raise AssertionError("the shift check must not commit")


def _shift_check(monkeypatch, shifts, checklists, masters=None):
    # checklist times are UTC; pretend the local time zone is UTC+1 (CET)
    monkeypatch.setattr(checklist, "_utc_to_local", lambda dt: dt + timedelta(hours=1))
    conn = FakeShiftCheckConnection(
        shifts, checklists, masters or [(1, "Dienstbeginn", "bar1"), (2, "Dienstende", "bar1")])
    findings = checklist.find_shifts_without_checklists(conn, months=1, tolerance_mins=60)
    return findings, conn


SHIFT_BAR1 = (2260, "2026-12-04", "bar1", datetime(2026, 12, 4, 20, 0), datetime(2026, 12, 5, 2, 0))


# A shift with one closed checklist near the first and another near the last invoice is fine:
# no finding. The checklist times are UTC and must be converted (+1h) before comparing.
def test_shift_check_complete_shift_has_no_finding(monkeypatch):
    findings, _ = _shift_check(monkeypatch, [SHIFT_BAR1], [
        (1, datetime(2026, 12, 4, 18, 30), "bar1"),  # 19:30 local, 30 min before the first
        (2, datetime(2026, 12, 5, 1, 45), "bar1"),   # 02:45 local, 45 min after the last
    ])
    assert findings == []


# Without any closed checklist both the start and the end checklist are reported missing.
def test_shift_check_reports_missing_checklists(monkeypatch):
    findings, _ = _shift_check(monkeypatch, [SHIFT_BAR1], [])
    assert findings == [checklist.ShiftChecklistFinding(
        checkpoint_id=2260, checkpoint_date="2026-12-04", waiter="bar1",
        first_invoice="2026-12-04T20:00:00", last_invoice="2026-12-05T02:00:00",
        start_checklist_found=False, end_checklist_found=False)]


# A checklist just outside the +/-1h window does not count (here 61 min before the first invoice);
# a closed checklist of another category does not count either.
def test_shift_check_ignores_checklists_outside_window_or_category(monkeypatch):
    findings, _ = _shift_check(monkeypatch, [SHIFT_BAR1], [
        (1, datetime(2026, 12, 4, 17, 59), "bar1"),  # 18:59 local
        (2, datetime(2026, 12, 5, 1, 0), "bar2"),    # right time, wrong category
    ])
    assert len(findings) == 1
    assert not findings[0].start_checklist_found
    assert not findings[0].end_checklist_found


# A short shift where one checklist lies near both invoices needs a second, different checklist:
# the start counts as found, the end as missing.
def test_shift_check_one_checklist_cannot_cover_start_and_end(monkeypatch):
    short_shift = (2261, "2026-12-05", "bar1", datetime(2026, 12, 5, 22, 0),
                   datetime(2026, 12, 5, 22, 30))
    findings, _ = _shift_check(monkeypatch, [short_shift], [
        (1, datetime(2026, 12, 5, 21, 10), "bar1"),  # 22:10 local, near both invoices
    ])
    assert len(findings) == 1
    assert findings[0].start_checklist_found
    assert not findings[0].end_checklist_found


# Waiters that are no checklist category (e.g. a manager account) can never pass, so they are
# left out instead of being reported for every shift.
def test_shift_check_skips_waiters_without_checklists(monkeypatch):
    chef_shift = (2259, "2026-12-02", "Chef/in", datetime(2026, 12, 2, 19, 0),
                  datetime(2026, 12, 2, 19, 0))
    findings, conn = _shift_check(monkeypatch, [chef_shift], [])
    assert findings == []
    assert not any("FROM checklists c" in q for q in conn.queries)


# The check must never write to the Wiffzack database: every statement is a SELECT.
def test_shift_check_only_reads(monkeypatch):
    _, conn = _shift_check(monkeypatch, [SHIFT_BAR1], [])
    assert conn.queries
    assert all(q.upper().startswith("SELECT") for q in conn.queries)


# The endpoint passes period and tolerance from [checklist] config and returns the findings.
@pytest.mark.usefixtures("mock_db_for_checklist_tests")
def test_api_shifts_without_checklist(monkeypatch):
    finding = checklist.ShiftChecklistFinding(
        checkpoint_id=1, checkpoint_date="2026-12-04", waiter="bar1",
        first_invoice="2026-12-04T20:00:00", last_invoice="2026-12-05T02:00:00",
        start_checklist_found=True, end_checklist_found=False)
    calls = []

    def fake_find(db, months, tolerance_mins):
        calls.append((months, tolerance_mins))
        return [finding]

    monkeypatch.setattr(server.checklist, "find_shifts_without_checklists", fake_find)
    monkeypatch.setitem(server.config, "checklist",
                        {"shift_check_months": 2, "shift_check_tolerance_mins": 30})
    with server.app.test_client() as client:
        resp = client.get("/api/checklist/shifts_without_checklist",
                          headers={"Accept": "application/json"})
    data = resp.get_json()
    assert data["success"] is True
    assert data["data"][0]["waiter"] == "bar1"
    assert data["data"][0]["end_checklist_found"] is False
    assert calls == [(2, 30)]
# endregion


# region checklists belong to their master by id
class RecordingConnection:
    """Records statements; answers every query with `rows`."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def execute_query(self, query, params=()):
        self.calls.append((" ".join(query.split()), tuple(params)))
        return self.rows

    def commit(self):
        pass


# A new checklist stores the id of the master it was created from (chm_id), so bars whose
# masters share a name ("Dienstbeginn") no longer share their checklists.
def test_create_checklist_from_master_stores_master_id():
    conn = RecordingConnection([(7, datetime(2026, 12, 18, 20, 0), False, "Dienstbeginn")])
    checklist.create_checklist_from_master(conn, 9)
    insert, params = conn.calls[0]
    assert "insert into checklists (chk_datum, chk_completed, chk_master_name, chk_master_id)" in insert
    assert "select getutcdate(), 0, chm_name, chm_id from checklist_master where chm_id = %s" in insert
    assert params == (9,)


# The open/closed checklist of a master is looked up by chk_master_id; only checklists from
# before the migration (chk_master_id NULL) fall back to the shared name.
def test_get_latest_checklist_matches_master_id_with_name_fallback():
    conn = RecordingConnection([(7, datetime(2026, 12, 18, 20, 0), False, "Dienstbeginn")])
    result = checklist.get_latest_checklist(conn, 9, 30, 0)
    query, params = conn.calls[0]
    assert ("(chk_master_id = %s or (chk_master_id is null and chk_master_name = "
            "(select chm_name from checklist_master where chm_id = %s)))") in query
    assert params == (9, 9, 30, 0)
    assert result.id == 7


# The review history of a master uses the same id match with name fallback.
def test_get_checklist_history_matches_master_id_with_name_fallback():
    conn = RecordingConnection([(7, datetime(2026, 12, 18, 20, 0), True, "Dienstbeginn")])
    history = checklist.get_checklist_history(conn, 9)
    query, params = conn.calls[0]
    assert "chk_master_id = %s or (chk_master_id is null" in query
    assert params == (9, 9)
    assert [c.id for c in history] == [7]


# The shift check maps a checklist to the category of its master by id; checklists without
# chk_master_id still map by name (to every category with a master of that name).
def test_shift_check_maps_checklists_by_master_id():
    conn = RecordingConnection([])
    checklist.get_closed_checklists_by_category(
        conn, datetime(2026, 12, 1), datetime(2026, 12, 18))
    query, _ = conn.calls[0]
    assert ("JOIN checklist_master m ON m.chm_id = c.chk_master_id "
            "OR (c.chk_master_id IS NULL AND m.chm_name = c.chk_master_name)") in query
# endregion
