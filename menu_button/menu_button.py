#!/usr/bin/env python3

import json
import subprocess
import tomllib
import os
import random
import signal
from typing import LiteralString, Any
from pathlib import Path
import urllib.parse
import urllib.request

from tkinter import (
    Tk, Frame, Menubutton, Menu, messagebox,
    Toplevel, Label, Button, PhotoImage
)


SCRIPT_DIR: Path = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH: Path = SCRIPT_DIR / "config.default.toml"
USER_CONFIG_DIR: Path = Path.home() / ".wiffzack_additions"
USER_CONFIG_PATH: Path = USER_CONFIG_DIR / "config.client.toml"

config: dict[str, Any] = {}
try:
    with open(DEFAULT_CONFIG_PATH, "rb") as f:
        config = tomllib.load(f)
except FileNotFoundError:
    print(
        f"Default configuration file not found at {DEFAULT_CONFIG_PATH}. Exiting.")
    exit(1)  # Good to exit if default is missing too
except tomllib.TOMLDecodeError as e:
    print(
        f"Error decoding default configuration file {DEFAULT_CONFIG_PATH}: {e}. Exiting.")
    exit(1)

try:
    with open(USER_CONFIG_PATH, "rb") as f:
        config_user: dict[str, Any] = tomllib.load(f)
        # This is fine if client.toml replaces whole sections like [client]
        config |= config_user
except FileNotFoundError:
    print(
        f"Client config not found. Please create a '{USER_CONFIG_PATH}' file.")
    exit(1)
except tomllib.TOMLDecodeError as e:
    print(
        f"Error decoding user configuration file {USER_CONFIG_PATH}: {e}. Exiting.")
    exit(1)

FRONTEND_URLS: dict[str, str] = {
    "all_articles": "/data_table/artikel",
    "sales": "/data_table/{client}/sales",
    "tallied_articles": "/data_table/{client}/tallied_articles",
    "latest_tallied_articles": "/data_table/{client}/latest_tallied_articles",
    "wardrobe_sales": "/data_table/wardrobe_sales",
    "messages": "/message/list?terminal={client}",
    "invoices_dlg": "/invoices?terminal={client}",
    "recipes": "/data_table/recipe/list?groupByColumn=0",
    "request_restart": "/api/restart",
    "alarm": "/alarm?terminal={client}",
    "jotd": "/jotd",
    "checklists": "/checklist?mode=complete&checklist_category={client}",
}

BACKEND_URLS: dict[str, str] = {
    "check_for_closed_checklists": "/api/checklist/latest/by_category/{client}",
    "invoices_without_closing_count": "/api/invoice/without_daily_closing_count",
    "print_documents": "/api/print/template_documents",
    "print_document": "/api/print/document/{name}",
}

CLIENT_NAME: LiteralString = config['client']['name']
WEB_SERVER: LiteralString = config['client']['web_server']
KIOSK_BROWSER_CMD: LiteralString = config['client']['browser_cmd']


class MenuButton(object):

    def __init__(self, master: Tk) -> None:
        frame: Frame = Frame(master)
        frame.pack()
        self.menuBtn: Menubutton = Menubutton(
            frame, text=u"Menü", width=100, height=50, font=("Helvetica", 24, "bold"))

        # Create the Menu object
        self.menu: Menu = Menu(self.menuBtn, tearoff=0)

        self.menu.add_command(label="Artikel", underline=0,
                              command=self.get_articles, font=("Helvetica", 18, "bold"))

        storageMenu: Menu = Menu(self.menu, tearoff=0)
        storageMenu.add_command(label="Ware anfordern", underline=0,
                                command=lambda: self.open_storage_mask("request"), font=("Helvetica", 18, "bold"))
        storageMenu.add_command(label="Ware annehmen", underline=0,
                                command=lambda: self.open_storage_mask("transfer"), font=("Helvetica", 18, "bold"))
        storageMenu.add_command(label="Stand", underline=0,
                                command=lambda: self.open_storage_mask("stock"), font=("Helvetica", 18, "bold"))
        self.menu.add_cascade(label='Lager', menu=storageMenu,
                              underline=0, font=("Helvetica", 18, "bold"))

        salesMenu: Menu = Menu(self.menu, tearoff=0)
        salesMenu.add_command(label="Umsatz", underline=0,
                              command=self.get_sales, font=("Helvetica", 18, "bold"))
        salesMenu.add_command(label="Bonierte Artikel", underline=0,
                              command=self.get_tallied_articles, font=("Helvetica", 18, "bold"))
        salesMenu.add_command(label="letzte Bonierungen", underline=0,
                              command=self.get_latest_tallied_articles, font=("Helvetica", 18, "bold"))
        salesMenu.add_command(label="Garderoben Umsatz", underline=0,
                              command=self.get_wardrobe_sales, font=("Helvetica", 18, "bold"))
        self.menu.add_cascade(label='Moneten', menu=salesMenu,
                              underline=0, font=("Helvetica", 18, "bold"))

        self.menu.add_command(label="Rechnungen", underline=0,
                              command=self.open_invoices_dlg, font=("Helvetica", 18, "bold"))

        self.menu.add_command(label="Checklisten", underline=0,
                              command=self.show_checklists, font=("Helvetica", 18, "bold"))

        self.menu.add_command(label="Nachrichten", underline=0,
                              command=self.show_messages, font=("Helvetica", 18, "bold"))

        self.menu.add_command(label="Rezepturen", underline=0,
                              command=self.show_recipes, font=("Helvetica", 18, "bold"))

        # template documents of the server, fetched again every time the menu opens
        self.print_menu: Menu = Menu(self.menu, tearoff=0,
                                     postcommand=self.make_print_menu)
        self.menu.add_cascade(label="Zum Drucken", menu=self.print_menu,
                              underline=0, font=("Helvetica", 18, "bold"))

        systemMenu: Menu = Menu(self.menu, tearoff=0)
        systemMenu.add_command(label='Logout', underline=0,
                               command=self.logout, font=("Helvetica", 18, "bold"))
        systemMenu.add_command(label='Reboot', underline=0,
                               command=self.reboot, font=("Helvetica", 18, "bold"))
        self.menu.add_cascade(label='System', menu=systemMenu,
                              underline=0, font=("Helvetica", 18, "bold"))

        alarmMenu: Menu = Menu(self.menu, tearoff=0)
        alarmMenu.add_command(label='Alarm', underline=0,
                              command=self.open_alarm_dlg, font=("Helvetica", 18, "bold"))
        self.menu.add_separator()
        self.menu.add_cascade(label='Alarm', menu=alarmMenu,
                              underline=0, font=("Helvetica", 18, "bold"))

        self.easter_egg_menu: Menu = Menu(self.menu, tearoff=0)
        self.make_easter_egg_menu()
        self.menu.add_cascade(
            label='Admin only', menu=self.easter_egg_menu, font=("Helvetica", 18, "bold"))
        self.easter_egg_menu.configure(
            postcommand=lambda: self.make_easter_egg_menu())

        if config["client"]["debug"]:
            debugMenu: Menu = Menu(self.menu, tearoff=0)
            debugMenu.add_command(label="Restart server process", underline=0,
                                  command=self.request_server_process_restart, font=("Helvetica", 18, "bold"))
            self.menu.add_separator()
            self.menu.add_cascade(label='Debug', menu=debugMenu,
                                  underline=0, font=("Helvetica", 18, "bold"))

        # Assign the Menu object to the Menubutton using the menu option
        self.menuBtn['menu'] = self.menu
        self.menuBtn.pack(side="left")

        self.check_for_unclosed_invoices()

    def open_storage_mask(self, mode: str) -> None:
        url: str = f"http://{WEB_SERVER}/storage/{mode}?terminal={CLIENT_NAME}"
        self.open_browser(url)

    def get_articles(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['all_articles']}")

    def get_sales(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['sales'].format(client=CLIENT_NAME)}")

    def get_tallied_articles(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['tallied_articles'].format(client=CLIENT_NAME)}")

    def get_latest_tallied_articles(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['latest_tallied_articles'].format(client=CLIENT_NAME)}")

    def get_wardrobe_sales(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['wardrobe_sales']}")

    def open_invoices_dlg(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['invoices_dlg'].format(client=CLIENT_NAME)}")

    def show_checklists(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['checklists'].format(client=CLIENT_NAME)}")

    def show_messages(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['messages'].format(client=CLIENT_NAME)}")

    def show_recipes(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['recipes']}")

    def make_print_menu(self) -> None:
        """Fill the "Zum Drucken" menu with the server's template documents."""
        self.print_menu.delete(0, 'end')
        url: str = f"http://{WEB_SERVER}{BACKEND_URLS['print_documents']}"
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                json_data: dict[str, Any] = json.loads(
                    response.read().decode('utf-8'))
            names: list[str] = json_data.get(
                "data", []) if json_data.get("success") else []
        except Exception as e:
            self.print_menu.add_command(label=f"Server nicht erreichbar: {e}",
                                        state="disabled", font=("Helvetica", 18, "bold"))
            return
        if not names:
            self.print_menu.add_command(label="Keine Dokumente vorhanden",
                                        state="disabled", font=("Helvetica", 18, "bold"))
        for name in names:
            self.print_menu.add_command(label=name, underline=0,
                                        command=lambda n=name: self.print_document(
                                            n),
                                        font=("Helvetica", 18, "bold"))

    def print_document(self, name: str) -> None:
        """Print a template document on this terminal's printer (server spools it)."""
        url: str = f"http://{WEB_SERVER}" + BACKEND_URLS['print_document'].format(
            name=urllib.parse.quote(name, safe=""))
        request: urllib.request.Request = urllib.request.Request(
            url, data=json.dumps({"terminal": CLIENT_NAME}).encode('utf-8'),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                json_data: dict[str, Any] = json.loads(
                    response.read().decode('utf-8'))
        except Exception as e:
            messagebox.showerror(  # type: ignore
                "Drucken", f"Fehler bei der Verbindung zum Server: {e}")
            return
        if json_data.get("success"):
            messagebox.showinfo(  # type: ignore
                "Drucken", f"„{name}“ wurde an den Drucker gesendet.")
        else:
            messagebox.showerror(  # type: ignore
                "Drucken", f"„{name}“ konnte nicht gedruckt werden: "
                f"{json_data.get('message', 'unbekannter Fehler')}")

    def open_browser(self, url: str) -> None:
        self.original_geometry = root.geometry()
        root.geometry("+0+0")
        self.menuBtn.configure(text="Kill")
        self.menuBtn['menu'] = ''
        self.menuBtn.bind('<Button-1>', self.kill_browser)

        kwargs = {}
        if os.name != 'nt':
            kwargs['start_new_session'] = True

        self.browser_process = subprocess.Popen(
            f"{KIOSK_BROWSER_CMD} \"{url}\"", shell=True, **kwargs)  # type: ignore
        self.monitor_browser()

    def kill_browser(self, event: Any) -> None:
        if self.browser_process and self.browser_process.poll() is None:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/F', '/T', '/PID',
                                str(self.browser_process.pid)])
            else:
                os.killpg(os.getpgid(self.browser_process.pid), signal.SIGKILL)

    def monitor_browser(self) -> None:
        if self.browser_process and self.browser_process.poll() is None:
            root.after(100, self.monitor_browser)
        else:
            if hasattr(self, 'original_geometry'):
                root.geometry(self.original_geometry)
            self.menuBtn.configure(text="Menü")
            self.menuBtn['menu'] = self.menu
            self.menuBtn.unbind('<Button-1>')
            self.browser_process = None

    def logout(self) -> None:
        # Check checklists before logging out
        if self.check_checklists():
            # If check_checklists returns True, it means it's okay to log out
            subprocess.run(["shutdown", "-l"])

    def reboot(self) -> None:
        subprocess.run(["shutdown", "-r"])

    def open_alarm_dlg(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['alarm'].format(client=CLIENT_NAME)}")

    def show_jotd(self) -> None:
        self.open_browser(
            f"http://{WEB_SERVER}{FRONTEND_URLS['jotd']}")

    def request_server_process_restart(self) -> None:
        answer: bool = messagebox.askyesno(  # type: ignore
            title="Restart server process", message="Do you really want to restart the server process?")
        if answer:
            url: str = f"http://{WEB_SERVER}{FRONTEND_URLS['request_restart']}"
            try:
                # allow newly opened window to become the top window
                if os.name == 'nt':
                    root.wm_attributes("-topmost", 0)
                with urllib.request.urlopen(url) as response:
                    if response.status == 200:
                        messagebox.showinfo(  # type: ignore
                            "Server Neustart", "Neustart-Anfrage an den Server gesendet.")
                    else:
                        messagebox.showerror(  # type: ignore
                            "Server Neustart", f"Fehler beim Senden der Neustart-Anfrage: {response.status}")
            except Exception as e:
                messagebox.showerror(  # type: ignore
                    "Server Neustart", f"Fehler bei der Verbindung zum Server: {e}")
            finally:  # enable always on top again
                if os.name == 'nt':
                    root.wm_attributes("-topmost", 1)

    def check_for_unclosed_invoices(self) -> None:
        url: str = f"http://{WEB_SERVER}{BACKEND_URLS['invoices_without_closing_count']}"
        try:
            with urllib.request.urlopen(url) as response:
                if response.status == 200:
                    response_data = response.read().decode('utf-8')
                    json_data = json.loads(response_data)
                    if json_data.get("data", {}).get("count", 0) > 0:
                        messagebox.showwarning(  # type: ignore
                            "Möglicher fehlender Tagesabschluss", "Es wurden Rechnungen ohne Tagesabschluss gefunden. Bitte überprüfen.")
        except Exception as e:
            messagebox.showerror(  # type: ignore
                "Möglicher fehlender Tagesabschluss", f"Fehler bei der Verbindung zum Server {url}: {e}")

    def check_checklists(self) -> bool:
        """
        Checks if required checklists are completed.
        If not, it shows a confirmation dialog.
        Returns True if logout should proceed, False otherwise.
        """
        url: str = f"http://{WEB_SERVER}{BACKEND_URLS['check_for_closed_checklists'].format(client=CLIENT_NAME)}"
        try:
            with urllib.request.urlopen(url) as response:
                if response.status == 200:
                    response_data = response.read().decode('utf-8')
                    json_data = json.loads(response_data)
                    # If success is true, checklists are fine, proceed with logout.
                    if not json_data.get("success", False):
                        # If success is false, show dialog and return its result.
                        return self.show_image_messagebox()
                else:
                    messagebox.showerror(  # type: ignore
                        "Checkliste Fehler", f"Fehler bei der Prüfung der Checklisten: {response.status}")
                    return False  # Don't logout on server error
        except Exception as e:
            messagebox.showerror(  # type: ignore
                "Checkliste Fehler", f"Fehler bei der Verbindung zum Server: {e}")
            return False  # Don't logout on connection error
        return True  # Default to allowing logout if checks pass

    def show_image_messagebox(self) -> bool:
        dialog = Toplevel(root)
        dialog.title("Achtung!")
        result = False  # Default to Cancel

        def on_ok() -> None:
            nonlocal result
            result = True
            dialog.destroy()

        def on_cancel() -> None:
            dialog.destroy()

        content_frame = Frame(dialog)
        content_frame.pack(padx=20, pady=20)

        try:
            img_path: Path = SCRIPT_DIR / "vasnarr_is_watching_you.gif"
            tk_img = PhotoImage(file=str(img_path))
            img_label = Label(content_frame, image=tk_img)
            # img_label.image = tk_img  # Keep a reference!
            img_label.pack(side="left", padx=(0, 15))
        except Exception as e:
            Label(content_frame, text=f"Bild konnte nicht geladen werden:\n{e}").pack(
                side="left", padx=(0, 15))

        message = "Es wurde keine abgeschlossene Checklist gefunden. Dennoch abmelden?"
        Label(content_frame, text=message, justify="left").pack(side="left")

        button_frame = Frame(dialog)
        button_frame.pack(pady=10)
        ok_button = Button(button_frame, text="OK", command=on_ok, width=10)
        ok_button.pack(side="left", padx=10)
        cancel_button = Button(
            button_frame, text="Abbrechen", command=on_cancel, width=10)
        cancel_button.pack(side="right", padx=10)

        dialog.transient(root)
        dialog.grab_set()
        root.wait_window(dialog)
        return result

    def dummyCmd(self) -> None:
        pass

    def make_easter_egg_menu(self) -> None:
        menu_labels: list[str] = [
            "Achtung, Minenfeld!",
            "Hier endet die Gemütlichkeit!",
            "Weiterklicken auf eigene Gefahr!",
            "Nicht öffnen – Monster drin!",
            "Klick hier und du bist gefeuert!",
            "Warnung: Langweilig!",
            "Nur für Mutige – oder Dumme!",
            "Hier wartet nur Enttäuschung!",
            "Weiter geht’s in den Abgrund!",
            "Nicht klicken – ernsthaft!",
            "Klick hier und dein Computer explodiert!",
            "Nur für Katzenliebhaber!",
            "Weiterklicken = Kaffeefleck auf Touchscreen!",
            "Hier beginnt die Langeweile!",
            "Warnung: Enthält Mathematik!",
            "Nicht öffnen – Pandorabüchse!",
            "Klick hier und du verlierst das Spiel!",
            "Weiterklicken führt zu Montagsgefühlen!",
            "Achtung: Hier wartet ein Papiertiger!",
            "Nicht klicken – außer du magst Fehler!",
            "Letzte Warnung!",
            "Nicht weiter!",
            "Weitergehen bedeutet Gefahr fürs System!",
            "Stop!!!",
            "Wer weitermacht wird gemeldet!"
        ]
        self.easter_egg_menu.delete(0, 'end')

        level1_menu: Menu = Menu(self.easter_egg_menu, tearoff=0)
        level2_menu: Menu = Menu(level1_menu, tearoff=0)
        level3_menu: Menu = Menu(level2_menu, tearoff=0)
        level4_menu: Menu = Menu(level3_menu, tearoff=0)

        self.easter_egg_menu.add_cascade(label=menu_labels.pop(
            random.randint(0, len(menu_labels) - 1)), menu=level1_menu,
            underline=0, font=("Helvetica", 18, "bold"))
        level1_menu.add_cascade(label=menu_labels.pop(
            random.randint(0, len(menu_labels) - 1)), menu=level2_menu,
            underline=0, font=("Helvetica", 18, "bold"))
        level2_menu.add_cascade(label=menu_labels.pop(
            random.randint(0, len(menu_labels) - 1)), menu=level3_menu,
            underline=0, font=("Helvetica", 18, "bold"))
        level3_menu.add_cascade(label=menu_labels.pop(
            random.randint(0, len(menu_labels) - 1)), menu=level4_menu,
            underline=0, font=("Helvetica", 18, "bold"))
        level4_menu.add_command(label=menu_labels.pop(
            random.randint(0, len(menu_labels) - 1)), underline=0,
            command=self.show_jotd, font=("Helvetica", 18, "bold"))


if __name__ == '__main__':
    root: Tk = Tk()

    # always on top only on windows
    if os.name == 'nt':
        root.wm_attributes("-topmost", 1)
    root.overrideredirect(True)
    root.geometry('100x50+0+350')

    app: MenuButton = MenuButton(root)

    root.mainloop()
