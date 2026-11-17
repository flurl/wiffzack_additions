## Creating New Messages

Messages are discovered by the server based on a specific directory structure and file naming convention.

**Base Directory for Messages:**
All messages reside within `server/assets/messages/`.

**Message Structure:**
Each message requires its own dedicated sub-folder within the base directory.
- The **name of this sub-folder** becomes the unique `path` for the message (e.g., `server/assets/messages/my_alert/` means the path is `my_alert`).
- Inside this sub-folder, you place **one primary content file**.
- The **name of this content file** (excluding the extension) becomes the `name` of the message.
- The **file extension** determines the `type` of the message (`txt` or `html`).

---

### 1. Text-Only Messages

- **Directory:** Create a new folder under `server/assets/messages/`.
  Example: `server/assets/messages/important_notice/`
- **File:** Inside this new folder, create a `.txt` file. The filename (without `.txt`) will be the message name.
  Example: `server/assets/messages/important_notice/system_update.txt`
  - `path`: `important_notice`
  - `name`: `system_update`
  - `type`: `txt`
- **Content:** Write your plain text content directly into this `.txt` file.

---

### 2. HTML Messages

- **Directory:** Create a new folder under `server/assets/messages/`.
  Example: `server/assets/messages/new_feature/`
- **File:** Inside this new folder, create an `.html` file. The filename (without `.html`) will be the message name.
  Example: `server/assets/messages/new_feature/announcement.html`
  - `path`: `new_feature`
  - `name`: `announcement`
  - `type`: `html`
- **Content:** Write your HTML content directly into this `.html` file.
- **Associated Assets (Images, CSS, etc.):**
  - If your HTML message uses local images, CSS files, or other assets, place these files **inside the same message folder** (e.g., inside `server/assets/messages/new_feature/`). You may create a subfolder for these assets if needed.
  - You can then reference them using relative paths within your HTML (e.g., `<img src="promo_image.png">`). The server will serve these assets correctly.

---

---

### 3. Folders (Categories)

Messages can be grouped into folders, which can be nested to any depth. In the UI
you tap a folder to open it and `⬅ ..` to go back up.

- A folder **without subfolders** that contains a `.txt`/`.html` file is a **single message**
  (the format described above). If it holds several message files, the first one by name is used.
- A folder **with subfolders** is a **category** and shows up as a folder in the UI.
- `.txt`/`.html` files placed directly in a category (or in the message root) are listed as
  messages too.
- Empty folders and folders starting with `.` are ignored. Entries are sorted by name.

Example:

```
server/assets/messages/
├── garderobe_einbonieren/            → message "Garderobe einbonieren"
│   └── Garderobe einbonieren.txt
└── schulungen/                       → folder "schulungen"
    ├── Allgemein.txt                 → message "Allgemein"
    ├── kassa/                        → message "Kassa" (single-message folder)
    │   └── Kassa.txt
    └── bar/                          → folder "bar" (has a subfolder)
        └── cocktails/                → message "Cocktails" (HTML with assets)
            ├── Cocktails.html
            └── mojito.png
```

Note: a folder that contains only message files and no subfolders is always treated as
**one** message. To show several messages inside a folder, give each one its own
subfolder or add at least one subfolder.

---

---

### 4. Messages by Email

The server can check IMAP mailboxes (config section `[mail]`, accounts in
`~/.wiffzack_additions/config.toml`). Every mail in the inbox is handled, read or not:

- **Subject format:** `PIN [YYYY-MM-DD] SUBJECT`, e.g. `4711 Bier ist aus` or
  `4711 2026-12-24 Weihnachtsfeier`. The subject must start with the configured PIN.
- The mail body (plain text; HTML-only mails are converted to text) becomes a message
  named after `SUBJECT`. It goes into the account's folder: the part of the address before
  the `@` (`1st_floor@example.org` → `1st_floor/`). If two accounts share that part,
  their full addresses are used instead. A `folder` setting in the account config overrides
  the name.
- **With a date** the message is only shown on that day and the day after; afterwards it
  is deleted automatically.
- Handled mails are marked as read and moved to the IMAP folder `processed`. Mails without
  the PIN (or with an invalid date) are moved to `ignored`.

Each imported mail gets its own message folder, which also holds a hidden `.message.json`
with metadata (sender, Message-ID, validity dates). You can add such a file to manually
created message folders too, e.g. `{"valid_from": "2026-12-24", "valid_until": "2026-12-25"}`.

---

### 5. Actions (Trigger Files)

A message folder containing `<action>.json` gets a button in the message view; the JSON
content is passed to the action. For mails, attach the file to the mail. Known actions:

| File                | Button          | Action                                  |
|---------------------|-----------------|-----------------------------------------|
| `invoice_info.json` | Rechnungsinfo   | shows event, invoice address (or organizer) and items; if `invoice_data.address` exists, offers to transfer it to Wiffzack (`adressen_basis`, see `[address_sync]` config) |

Other JSON attachments are ignored. New actions are added in `server/lib/messages.py`
(`ACTION_TYPES`) and `client/src/messageActions.js`.

---

After creating the necessary folder and file(s), the server should automatically pick up the new message.
