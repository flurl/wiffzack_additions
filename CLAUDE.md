# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Wiffzack Additions** enhances the [Wiffzack](https://finanzkasse.at) tally counter software for hospitality environments, focusing on storage/inventory management, invoicing, checklists, and messaging. It is a kiosk-oriented system deployed across multiple bar terminals. It reads and writes the **existing Wiffzack SQL Server database** directly (German table/column names such as `artikel_basis`, `lager_details`; stored procedures like `insert_lagerdetail`; functions like `internal_lager_artikel_by_priority`), plus some of its own tables (`checklist_*`).

Production runs on **Windows** (see `tools/*.cmd`, `tools/*.ps1`, `menu_button/launch_on_top.ps1`); development happens on Linux (`venv_linux/` at repo root, gitignored). If the system Python is upgraded the venv breaks (it symlinks `/usr/bin/python3`); rebuild with `python3 -m venv --clear venv_linux && venv_linux/bin/pip install -r requirements-dev.txt`.

## Architecture

- **`client/`** — Vue 3 + Vite SPA (served by Flask in production from `client/dist/`)
- **`server/`** — Flask REST API + SQL Server (pymssql); serves both API and static frontend
- **`menu_button/`** — Tkinter on-screen launcher that opens Chromium in kiosk mode with `?terminal=<client.name>` URLs
- **`bluetooth_beacon/`** — ESP32 firmware (PlatformIO) + Python watcher (`python_client/bt_storage_watcher.py`) that polls the API and signals LED indicators
- **`tools/`** — ops scripts: `watchdog.cmd` (restart loop), invoice print/monitor PowerShell scripts, SQL helpers
- **`docs/`** — `README.md` (setup per component), `API.md`, `client.md`

### Key Backend Files

- `server/server.py` — Flask app with all routes (~50), grouped by `# region` comments
- `server/wiffzack/db_repository.py` — `DatabaseRepository`: articles, storage, sales, invoices, recipes queries
- `server/wiffzack/db_connection.py` — `DatabaseConnection`: pymssql connect (`tds_version="7.0"`), `execute_query`, `commit`/`rollback`
- `server/wiffzack/db.py` — `Database` facade (deprecated) that delegates to repository then connection; still what `get_db()` returns
- `server/wiffzack/types.py` — `DBResult` (`list[tuple] | None`), `Article`, `StorageModifier`
- `server/lib/config.py` — TOML config loader; merges base config with `~/.wiffzack_additions/config.toml`
- `server/lib/checklist.py` — checklist dataclasses + functions taking a `DatabaseConnection` (call with `get_db().connection`)
- `server/lib/messages.py` — file-based messages below `server/assets/messages/`: leaf folders are single messages, folders with subfolders are categories (see `assets/messages/README.md`); `.message.json` metadata (date-bound validity) and `<type>.json` action files (`ACTION_TYPES`)
- `server/lib/mail_import.py` — polls IMAP accounts (`[mail]` config) and saves mails whose subject is `PIN [YYYY-MM-DD] SUBJECT` as messages in a per-account folder; runs as a daemon thread started in `server.py`'s `__main__` (a separate process would be killed by `watchdog.cmd`'s `taskkill /IM python.exe`). Manual run: `python -m lib.mail_import --once`
- `server/lib/address_sync.py` — transfers `invoice_data.address` of an `invoice_info` message to `adressen_basis` (preview → confirm → insert/update via `DatabaseRepository.insert_address`/`update_address`) and mails a summary via the message's mail account. **Dry-run unless `[address_sync] write_enabled = true`**: `DatabaseConnection.execute_write(..., dry_run=True)` only logs the statement
- `server/lib/document_print.py` — prints arbitrary documents on the receipt printers via one `print_document(name, params, terminal)`: *registered documents* (`DOCUMENTS`: template + context builder from params, e.g. `invoice_info`) or *template documents* (`print_templates/documents/*.html`, no code; `Testdruck.html` shows all features; listed by `GET /api/print/template_documents` for the menu button's "Zum Drucken" menu). Renders `step` templates (`strip=False, escape=True`; helpers `columns()`, `money()`, `vertical_table()` (box-drawing grid, needs line spacing = char height; `rotate_labels=True` → `<rot>` markup, use `{{!...}}`, font a only); values `terminal`, `date`, `time`, `now`) via `EscPosHTMLParser` and spools to `spool/<terminal>/` (terminal name = waiter name = invoice spool folder). Endpoint `POST /api/print/document/<name>`; client: `PrintButton.vue` / `usePrintDocument.js`. `step` evaluates `{{...}}` even inside HTML comments
- `server/print_service.py` — standalone invoice renderer (ESC/POS or HTML) using `step` templates from `server/print_templates/` and `lib/EscPos/EscPosHTMLParser.py`

### Key Frontend Files

- `client/src/main.js` — App entry: fetches `/config.json`, sets up i18n (all `en` + `de` strings inline, default locale `de`), fetches terminal configs, then mounts
- `client/src/router/index.js` — All routes (memory history mode for kiosk)
- `client/src/composables/` — `useApiData` (generic GET + loading/error), `useStorageData`, `useChecklist`
- `client/src/components/Storage.vue` — main storage screen; behaviour depends on `mode` route param
- `client/src/config.default.js` — Default backend host (port 5000 on the host that served the page)

## Commands

### Frontend (`client/`)

```bash
npm install       # Install dependencies
npm run dev       # Dev server with hot-reload (port 5173)
npm run build     # Production build → client/dist/
npm run preview   # Preview production build
```

### Backend — run everything from inside `server/`

```bash
pip install -r ../requirements-dev.txt    # dev deps (pytest, stubs) + requirements.txt; both at repo root
python server.py                          # Run dev server (host/port from [server] config)
pytest test_server.py                     # Run all tests
pytest test_server.py -v -k "test_name"   # Run a single test
```

The working directory **must** be `server/`: `logging.conf`, `logs/`, `assets/`, `stupidstuff.json`, `print_templates/`, `spool/`, `.restart` and the `print_service.py` subprocess are all resolved relative to CWD.

## Backend Conventions

- **DB access per request:** `get_db()` stores a connected `Database` in `flask.g`; `teardown_db` closes it. Credentials come from `config["database"]`.
- **Raw tuples:** repository methods return `DBResult` (rows as tuples); routes index into them (`result[0][0]`). Check for `None`/empty results before indexing.
- **Explicit transactions:** writes must call `commit()` (repository and `lib/checklist.py` do this themselves; `update_storage` rolls back on error).
- **Response shape:** JSON `{"success": bool, ...}` with `data`, `message` or `config`. Use `mk_response(data, heading)` for read endpoints — it returns JSON or, when the client prefers `text/html`, renders `templates/data_table.html` (used by the `DataTable` view / direct browser access). Errors generally return `success: False` with HTTP 200, not error status codes.
- Many state-changing endpoints are `GET` (e.g. `empty_storage`, `checklist/close`, `restart`, `set_init_inventory`) because the kiosk client calls them that way — don't "fix" this without updating the client.
- **The catch-all `serve_vue_app` route must remain the last route** in `server.py`.
- Storage movements are logged to the `storage_transfer` logger (pipe-separated `Action|amount|id-name|storage_id-name`); keep that format.
- **Printing:** `/api/invoice/print/<id>` and `/api/invoice/html/<id>` spawn `python print_service.py` and write `<invoice_id>:<template>:<escpos|html>` to its stdin. ESC/POS output goes to `spool/<waiter>/`; HTML is printed to stdout in `iso-8859-1`. Other documents are rendered in-process by `lib/document_print.py` (no DB, no subprocess); add a template + `DOCUMENTS` entry for a new one.
- **Restart:** `/api/restart` touches `server/.restart`; `tools/watchdog.cmd` (Windows) kills Python and restarts the server.

## Testing

- All tests are in `server/test_server.py` (file starts with `# type: ignore`). They use Flask's `test_client()` and **never hit a real DB**: `monkeypatch.setattr(server, "get_db", ...)` with a `MagicMock`; checklist tests use the `mock_db_for_checklist_tests` fixture. Subprocess, `urlopen`, filesystem access are monkeypatched likewise.
- Add a test for every new/changed endpoint following this pattern.
- The autouse fixture `no_real_database` makes `pymssql.connect` fail in every test; address-sync tests use a `FakeCursor` behind a real `DatabaseConnection`.

## Configuration

### Server

Base config: `server/config.toml`
User override: `~/.wiffzack_additions/config.toml` (recursively merged, takes precedence)

Key sections: `[database]`, `[server]` (`host`, `port`, `debug`, `init_stock_directory`), `[alarm]` (`url` with `{location}` placeholder), `[checklist]` (`expiry_mins`), `[mail]` (`enabled`, `poll_interval_secs`, `pin`, `processed_folder`, `ignored_folder`, `[[mail.accounts]]` — put accounts/passwords in the user config; TOML lists are replaced, not merged), `[address_sync]` (`write_enabled` — must be explicitly `true` before anything is written to `adressen_basis`; `notify_recipients`), `[terminal_config.<name>]`

### Client (runtime)

Default API host defined in `client/src/config.default.js`: `<page protocol>//<page hostname>:5000`, so LAN clients work without extra config.
Override at runtime by creating `client/public/config.json`:
```json
{ "backendHost": "http://your-server-ip:5000" }
```

### Menu Button

Requires `~/.wiffzack_additions/config.client.toml`. Copy from `menu_button/config.default.toml`.
Key fields: `client.name` (terminal id), `client.web_server`, `client.browser_cmd`, `client.debug`.

## Terminal & URL Parameters

The client reads `?terminal=<name>` (e.g. `bar1`, `lager`) and optionally `?destTerminal=<name>`. On startup `main.js` fetches `/api/get_config/<name>` for each and exposes them as `$terminalConfig` / `$destTerminalConfig` global properties. A terminal config holds storage IDs (`storage_id`, `request_storage_id`, `transfer_storage_id`).

## Storage System

Storage IDs (from `config.toml`): central warehouse `lager` = `0`; per bar terminal a request storage (`1`), transfer storage (`2`) and the bar's own storage (`3`).

`Storage.vue` modes (`/storage/:mode`) map source → destination:

| mode         | source                              | destination                          |
|--------------|-------------------------------------|--------------------------------------|
| `request`    | none (all articles, add only)       | terminal's `request_storage_id`      |
| `distribute` | destTerminal's `request_storage_id` | destTerminal's `transfer_storage_id` |
| `transfer`   | terminal's `transfer_storage_id`    | terminal's `storage_id`              |
| `stock`      | terminal's `storage_id`             | `transfer_storage_id`                |

Moves go through `POST /api/update_storage[/from/<id>][/to/<id>]` (built in `useStorageData.js`) (`?method=absolute` for absolute amounts). Initial inventory: `GET /api/set_init_inventory/storage/<id>` loads `server/assets/init/<storage name>.csv` (`;`-separated, columns `article_id;amount`).

## Frontend Conventions

- **Screen size:** every screen and dialog must fit on an **800×600** display (smallest kiosk terminal). Check layouts at that size; important controls (OK/confirm/back buttons, totals) must stay visible without scrolling the page — let long content scroll inside its own container instead.
- **i18n:** every user-facing string goes into `main.js` under `message.*` in **both** `en` and `de`.
- API base URL always comes from `inject('config').backendHost`; prefer `useApiData` for simple GETs.
- `@` aliases `client/src`; SCSS variables from `assets/_variables.scss` are auto-injected into every component (see `vite.config.js`).
- `main.js` uses top-level `await` (build target `es2022`).

## Vue Router

Uses **memory history** (not hash or HTML5 history) — required for kiosk mode where `window.close()` is used and there's no real URL bar. The initial route is pushed manually from `window.location.pathname`. Do not change this.

## Commit Style

Conventional Commits: `feat`, `fix`, `refactor`, `style`, `test`, `docs` (optional scope, e.g. `feat(invoices): ...`)
