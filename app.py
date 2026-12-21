"""Interface Windows du diagnostic iPhone."""
import asyncio
import queue
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import qrcode
from pymobiledevice3.exceptions import ConnectionFailedToUsbmuxdError

if "--selftest" in sys.argv:  # un exécutable sans console doit écrire ses erreurs dans le fichier
    def _log(kind, value, trace):
        with open(sys.argv[-1], "w", encoding="utf-8") as handle:
            traceback.print_exception(kind, value, trace, file=handle)

    sys.excepthook = _log
    try:
        import engine
    except BaseException:
        _log(*sys.exc_info())
        sys.exit(1)

import engine
import manual

COLORS = {engine.OK: "#1a7f37", engine.WARN: "#9a6700", engine.BAD: "#cf222e", engine.INFO: "#1f2328"}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Diagnostic iPhone")
        scale = self.winfo_fpixels("1i") / 96  # zoom d'affichage Windows
        px = lambda n: int(n * scale)
        ttk.Style(self).configure("Treeview", rowheight=px(24))
        width = min(px(1050), self.winfo_screenwidth() - 40)
        height = min(px(660), self.winfo_screenheight() - 100)
        self.geometry(f"{width}x{height}")
        self.events = queue.Queue()
        self.devices = {}
        self.sections = None
        self.sections_udid = None
        self.manual = {}  # udid -> {test: "ok" | "bad"}
        self.tests_window = None
        self.busy = False
        self.scanning = False

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.buttons = {}
        for key, label, command in (
                ("diag", "Diagnostiquer (envoie l'invitation)", self.start_diagnostic),
                ("tests", "Tests écran / caméras / boutons", self.open_tests),
                ("wifi", "Autoriser le Wi-Fi pour cet iPhone", self.start_wifi),
                ("export", "Exporter le rapport", self.export)):
            self.buttons[key] = ttk.Button(top, text=label, command=command)
            self.buttons[key].pack(side="left", padx=(0, 8))

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8)

        self.listing = ttk.Treeview(body, columns=("link",), height=10, selectmode="browse")
        self.listing.heading("#0", text="iPhone détectés")
        self.listing.heading("link", text="Lien")
        self.listing.column("#0", width=px(150))
        self.listing.column("link", width=px(55), anchor="center")
        self.listing.bind("<<TreeviewSelect>>", lambda e: self.refresh_buttons())
        self.px = px
        body.add(self.listing, weight=1)

        self.report = ttk.Treeview(body, columns=("value", "note"))
        self.report.heading("#0", text="Test")
        self.report.heading("value", text="Résultat")
        self.report.heading("note", text="Remarque")
        self.report.column("#0", width=px(240))
        self.report.column("value", width=px(230))
        self.report.column("note", width=px(300))
        for state, color in COLORS.items():
            self.report.tag_configure(state, foreground=color)
        body.add(self.report, weight=4)

        self.status = tk.StringVar(value="Branchez un iPhone par câble, puis déverrouillez-le.")
        ttk.Label(self, textvariable=self.status, padding=8, font=("Segoe UI", 10, "bold")).pack(fill="x")

        self.refresh_buttons()
        self.after(100, self.pump)
        self.scan()

    # --- fils d'exécution : l'interface n'est touchée que depuis pump() ---
    def run(self, coroutine, done):
        def work():
            try:
                result, error = asyncio.run(coroutine), None
            except Exception as e:
                result, error = None, e
            self.events.put(lambda: done(result, error))

        threading.Thread(target=work, daemon=True).start()

    def pump(self):
        while not self.events.empty():
            self.events.get()()
        self.after(100, self.pump)

    def scan(self):
        if not self.busy and not self.scanning:
            self.scanning = True
            self.run(engine.discover(), self.scanned)
        self.after(4000, self.scan)

    def scanned(self, found, error):
        self.scanning = False
        if error:
            self.status.set("Service Apple introuvable : installez « Appareils Apple » ou iTunes.")
            return
        self.devices = found
        for udid in self.listing.get_children():
            if udid not in found:
                self.listing.delete(udid)
        for udid, info in found.items():
            text, values = info["name"], (info["link"],)
            if self.listing.exists(udid):
                self.listing.item(udid, text=text, values=values)
            else:
                self.listing.insert("", "end", iid=udid, text=text, values=values)
        if found and not self.listing.selection():
            self.listing.selection_set(next(iter(found)))
        self.refresh_buttons()

    def selected(self):
        choice = self.listing.selection()
        if choice and choice[0] in self.devices:
            return choice[0], self.devices[choice[0]]
        return None

    def refresh_buttons(self):
        ready = not self.busy and self.selected() is not None
        self.buttons["diag"].state(["!disabled" if ready else "disabled"])
        self.buttons["wifi"].state(["!disabled" if ready else "disabled"])
        self.buttons["tests"].state(["!disabled" if self.selected() else "disabled"])
        self.buttons["export"].state(["!disabled" if self.report_sections() and not self.busy else "disabled"])

    def set_busy(self, busy):
        self.busy = busy
        self.refresh_buttons()

    def progress(self, message):
        self.events.put(lambda: self.status.set(message))

    async def with_client(self, udid, link, action):
        self.progress("Regardez l'iPhone : « Se fier à cet ordinateur ? » → Se fier, puis saisir le code.")
        client = await engine.connect(udid, link)
        try:
            return await action(client)
        finally:
            await client.close()

    def start_diagnostic(self):
        target = self.selected()
        if not target or self.busy:
            return
        udid, info = target
        self.sections, self.sections_udid = None, udid
        self.show_report()
        self.set_busy(True)
        action = lambda client: engine.diagnose(client, self.progress)
        self.run(self.with_client(udid, info["link"], action), self.diagnosed)

    def diagnosed(self, sections, error):
        self.set_busy(False)
        if error:
            self.failed(error, self.start_diagnostic)
            return
        self.sections = sections
        self.show_report()
        self.status.set("Terminé — " + engine.verdict(self.report_sections())[1])
        self.refresh_buttons()

    def report_sections(self):
        """Diagnostic automatique et tests manuels du même iPhone."""
        return (self.sections or []) + manual.sections(self.manual.get(self.sections_udid))

    def show_report(self):
        self.report.delete(*self.report.get_children())
        for title, rows in self.report_sections():
            parent = self.report.insert("", "end", text=title, open=True)
            for label, value, state, note in rows:
                self.report.insert(parent, "end", text=label, values=(value, note), tags=(state,))

    def open_tests(self):
        target = self.selected()
        if not target:
            return
        udid, info = target
        if self.tests_window:
            self.tests_window.close()
        if udid != self.sections_udid:
            if self.busy:
                return
            self.sections, self.sections_udid = None, udid
            self.show_report()
        try:
            self.tests_window = TestsWindow(self, udid, info["name"])
        except OSError as e:
            messagebox.showerror("Erreur", f"Impossible de démarrer la page de test : {e}")

    def set_result(self, udid, key, value):
        results = self.manual.setdefault(udid, {})
        if value:
            results[key] = value
        else:
            results.pop(key, None)
        if udid == self.sections_udid:
            self.show_report()
            self.refresh_buttons()

    def failed(self, error, retry):
        if isinstance(error, engine.TrustError):
            self.status.set("Invitation non acceptée.")
            if messagebox.askretrycancel("Invitation non acceptée", f"{error}\n\nRenvoyer l'invitation ?"):
                retry()
        else:
            self.status.set("Échec.")
            messagebox.showerror("Erreur", f"{type(error).__name__} : {error}\n\n"
                                           "Vérifiez le câble et que l'iPhone est déverrouillé.")

    def start_wifi(self):
        target = self.selected()
        if not target or self.busy:
            return
        udid, info = target
        if not messagebox.askyesno("Accès Wi-Fi", "Ceci modifie un réglage de l'iPhone : il restera "
                                   "joignable par ce PC sur le même réseau, sans câble.\n\n"
                                   "Le propriétaire est-il d'accord ?"):
            return
        self.set_busy(True)

        def done(_, error):
            self.set_busy(False)
            if error:
                self.failed(error, self.start_wifi)
            else:
                self.status.set("Wi-Fi autorisé : vous pouvez débrancher le câble (même réseau).")

        self.run(self.with_client(udid, info["link"], engine.enable_wifi), done)

    def export(self):
        path = filedialog.asksaveasfilename(defaultextension=".html", filetypes=[("Rapport HTML", "*.html")],
                                            initialfile="diagnostic-iphone.html")
        if path:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(engine.html_report(self.report_sections()))
            self.status.set(f"Rapport enregistré : {path}")


class TestsWindow(tk.Toplevel):
    """QR code à scanner avec l'iPhone, et saisie manuelle possible sur le PC."""

    def __init__(self, app, udid, name):
        super().__init__(app)
        self.app, self.udid = app, udid
        self.title(f"Tests manuels — {name}")
        self.server = manual.TestServer(
            lambda key, value: app.events.put(lambda: self.received(key, value)))
        self.protocol("WM_DELETE_WINDOW", self.close)

        left = ttk.Frame(self, padding=12)
        left.pack(side="left", anchor="n")
        code = qrcode.QRCode(border=2)
        code.add_data(self.server.url)
        matrix = code.get_matrix()
        size = app.px(240) // len(matrix)
        canvas = tk.Canvas(left, width=size * len(matrix), height=size * len(matrix),
                           background="white", highlightthickness=0)
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if dark:
                    canvas.create_rectangle(x * size, y * size, (x + 1) * size, (y + 1) * size,
                                            fill="black", width=0)
        canvas.pack()
        address = ttk.Entry(left, width=36, justify="center")
        address.insert(0, self.server.url)
        address.state(["readonly"])
        address.pack(pady=6)
        ttk.Label(left, wraplength=app.px(260), justify="left",
                  text="Scannez avec l'appareil photo de l'iPhone.\nL'iPhone et le PC doivent être sur le "
                       "même Wi-Fi. Si Windows le demande, autorisez l'accès sur les réseaux privés.").pack()

        grid = ttk.Frame(self, padding=12)
        grid.pack(side="left")
        self.values = {}
        results = app.manual.get(udid, {})
        for row, (key, group, label, *_) in enumerate(manual.TESTS):
            ttk.Label(grid, text=f"{group} : {label}").grid(row=row, column=0, sticky="w", padx=(0, 12))
            var = self.values[key] = tk.StringVar(value=results.get(key, ""))
            for column, (value, text) in enumerate((("ok", "OK"), ("bad", "Défaut"), ("", "Non testé")), 1):
                ttk.Radiobutton(grid, text=text, value=value, variable=var,
                                command=lambda k=key: app.set_result(udid, k, self.values[k].get())
                                ).grid(row=row, column=column, padx=4)

    def received(self, key, value):
        self.app.set_result(self.udid, key, value)
        if self.winfo_exists():
            self.values[key].set(value)

    def close(self):
        self.server.close()
        self.app.tests_window = None
        self.destroy()


if __name__ == "__main__":
    if "--selftest" in sys.argv:  # vérifie que l'exécutable embarque tout
        try:
            result = f"OK {len(asyncio.run(engine.discover()))}"
        except ConnectionFailedToUsbmuxdError:  # PC sans service Apple : les imports sont bons
            result = "OK sans service Apple"
        with open(sys.argv[-1], "w", encoding="utf-8") as handle:
            handle.write(result)
    else:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # texte net sur écran zoomé
        App().mainloop()
