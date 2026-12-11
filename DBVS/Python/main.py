"""DBVS - Doorstep Biometric Voting System main launcher.

This file is only a navigation launcher. It starts admin.py, vi.py, and eci.py
as separate processes and does not implement or modify their functionality.

Navigation: while a panel is open the launcher stays alive but hidden. When the
panel's EXIT button closes it (or the panel ends for any reason) the launcher
shows the main selection screen again - DBVS never has to be restarted, only one
instance of a panel can run at a time, and the closed panel releases the
Arduino COM port.
"""

from __future__ import annotations

import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

try:
    from PIL import Image, ImageTk
except ImportError:  # the logo falls back to the simple "D" emblem
    Image = None
    ImageTk = None

import theme


# Resolve paths relative to this file, never relative to the shortcut's
# working directory (which may be the Desktop or another folder).
BASE_DIR = Path(__file__).resolve().parent
APPLICATIONS = {
    "admin": ("admin.py", "ADMIN PANEL"),
    "voter": ("vi.py", "VOTER PANEL"),
    "monitoring": ("eci.py", "MONITORING PANEL"),
}

# Colour palette
BG = "#08111F"
PANEL = "#101D30"
PANEL_HOVER = "#172943"
TEXT = "#F4F7FC"
MUTED = "#9BAAC0"
BORDER = "#263A54"
ACCENTS = {
    "admin": "#3978F6",
    "voter": "#13A887",
    "monitoring": "#8B68E8",
}

# Gradient stripe on top of each gateway button: saffron / white / green.
STRIPES = {
    "admin": theme.STRIPE_SAFFRON,
    "voter": theme.STRIPE_WHITE,
    "monitoring": theme.STRIPE_GREEN,
}

FOOTER_TEXT = "DBVS  |  MAIN CONTROL INTERFACE"
LOGO_PATH = BASE_DIR / "assets" / "dbvs_logo.png"
CARD_WIDTH = 250
CARD_HEIGHT = 66
PROCESS_POLL_MS = 300
HIDE_DELAY_MS = 1200


def python_gui_executable() -> str:
    """Use pythonw.exe for child GUI apps when it is beside python.exe.

    pythonw.exe belongs to the same Python installation and avoids opening
    an unnecessary console window on Windows. Fall back to sys.executable.
    """
    current = Path(sys.executable)
    if sys.platform == "win32" and current.name.lower() == "python.exe":
        candidate = current.with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return sys.executable


class DBVSLauncher:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root

        # The one panel process that is currently open (None = main screen).
        self.active_process: subprocess.Popen | None = None
        self.active_key: str | None = None
        self.logo_image = None
        self.status_label: tk.Label | None = None

        # Build the complete interface while the top-level is withdrawn. This
        # prevents the default small Tk window from being shown before the
        # fullscreen geometry is ready, avoiding a visible startup resize.
        self.root.withdraw()
        self.root.title("DBVS | Main Launcher")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)

        # Use one Windows-compatible borderless fullscreen strategy:
        # override-redirect + the monitor's screen dimensions. Do not combine
        # override-redirect with Tk's native -fullscreen attribute; Tk raises
        # TclError for that combination on Windows.
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.root.overrideredirect(True)
        self.root.geometry(f"{screen_width}x{screen_height}+0+0")

        self.root.bind("<F11>", lambda _event: "break")
        self.root.protocol("WM_DELETE_WINDOW", self.exit_launcher)

        self._build_interface()

        # Map the already-laid-out window once. There are no follow-up
        # fullscreen/state/geometry transitions during startup.
        self.root.after_idle(self.root.deiconify)

    def _build_interface(self) -> None:
        self.root.grid_rowconfigure(0, weight=0)
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_rowconfigure(2, weight=0)
        self.root.grid_columnconfigure(0, weight=1)

        # Saffron / white / green gradient strips along the top and bottom edge.
        theme.TricolorBar(self.root, height=10, bg=BG).grid(row=0, column=0, sticky="ew")
        theme.TricolorBar(self.root, height=10, bg=BG).grid(row=2, column=0, sticky="ew")

        page = tk.Frame(self.root, bg=BG)
        page.grid(row=1, column=0, sticky="nsew")
        page.grid_rowconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=0)
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        # Main content stays centered on different laptop resolutions.
        content = tk.Frame(page, bg=BG)
        content.grid(row=1, column=0, sticky="ew", padx=40)
        content.grid_columnconfigure(0, weight=1)

        header = tk.Frame(content, bg=BG)
        header.grid(row=0, column=0, pady=(0, 30))

        self.logo_image = self._load_logo()
        if self.logo_image is not None:
            tk.Label(
                header, image=self.logo_image, bg=BG, bd=0,
                highlightthickness=0,
            ).pack(pady=(0, 14))
        else:
            # Logo file or Pillow unavailable: keep the original simple emblem.
            emblem = tk.Canvas(
                header, width=58, height=58, bg=BG,
                highlightthickness=0, bd=0,
            )
            emblem.pack(pady=(0, 18))
            emblem.create_oval(4, 4, 54, 54, fill="#142B48", outline="#31577F", width=2)
            emblem.create_text(29, 29, text="D", fill="#78B7FF", font=("Segoe UI", 25, "bold"))

        theme.GradientText(
            header,
            text="DOORSTEP BIOMETRIC VOTING SYSTEM",
            font=("Segoe UI", 27, "bold"),
            bg=BG,
        ).pack()
        tk.Label(
            header,
            text="SECURE  •  RELIABLE  •  BIOMETRIC-BASED VOTING",
            font=("Segoe UI", 10, "bold"),
            fg=MUTED,
            bg=BG,
        ).pack(pady=(12, 0))

        theme.TricolorBar(content, height=3, bg=BG).grid(
            row=1, column=0, sticky="ew", pady=(0, 28)
        )

        tk.Label(
            content,
            text="SELECT AN APPLICATION",
            font=("Segoe UI", 11, "bold"),
            fg="#C5D2E4",
            bg=BG,
        ).grid(row=2, column=0, pady=(0, 22))

        cards = tk.Frame(content, bg=BG)
        cards.grid(row=3, column=0)

        card_data = [
            ("admin", "ADMIN PANEL"),
            ("voter", "VOTER PANEL"),
            ("monitoring", "MONITORING PANEL"),
        ]

        for column, (key, title) in enumerate(card_data):
            cards.grid_columnconfigure(column, weight=1, uniform="cards")
            self._make_card(cards, column, key, title)

        footer = tk.Frame(page, bg=BG)
        footer.grid(row=2, column=0, sticky="sew", padx=42, pady=(0, 24))
        footer.grid_columnconfigure(0, weight=1)

        self.status_label = tk.Label(
            footer,
            text=FOOTER_TEXT,
            font=("Segoe UI", 9),
            fg="#71839B",
            bg=BG,
        )
        self.status_label.grid(row=0, column=0, sticky="w")

        exit_button = tk.Button(
            footer,
            text="EXIT  ✕",
            command=self.exit_launcher,
            font=("Segoe UI", 10, "bold"),
            fg="#F4D5D5",
            bg="#492631",
            activeforeground=TEXT,
            activebackground="#67303E",
            relief="flat",
            bd=0,
            padx=24,
            pady=11,
            cursor="hand2",
            takefocus=True,
        )
        exit_button.grid(row=0, column=1, sticky="e")
        exit_button.bind("<Enter>", lambda _e: exit_button.configure(bg="#67303E"))
        exit_button.bind("<Leave>", lambda _e: exit_button.configure(bg="#492631"))

    def _load_logo(self):
        """Load the supplied DBVS biometric logo at its original aspect ratio."""
        if Image is None or ImageTk is None or not LOGO_PATH.is_file():
            return None
        try:
            with Image.open(LOGO_PATH) as source:
                logo = source.convert("RGBA")
            height = max(110, min(190, int(self.root.winfo_screenheight() * 0.24)))
            width = max(1, round(logo.width * height / logo.height))
            logo = logo.resize((width, height), Image.LANCZOS)
            return ImageTk.PhotoImage(logo)
        except Exception as error:
            print(f"Could not load the DBVS logo ({LOGO_PATH}): {error}")
            return None

    def _make_card(
        self,
        parent: tk.Widget,
        column: int,
        key: str,
        title: str,
    ) -> None:
        accent = ACCENTS[key]
        card = tk.Frame(
            parent,
            bg=PANEL,
            width=CARD_WIDTH,
            height=CARD_HEIGHT,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=accent,
            cursor="hand2",
        )
        card.grid(row=0, column=column, padx=12)
        card.pack_propagate(False)

        stripe = theme.GradientBar(card, STRIPES[key], height=5, bg=PANEL)
        stripe.pack(fill="x", side="top")

        title_label = tk.Label(
            card, text=title, font=("Segoe UI", 14, "bold"),
            fg=TEXT, bg=PANEL, cursor="hand2",
        )
        title_label.pack(expand=True, fill="both")

        def set_hover(active: bool) -> None:
            background = PANEL_HOVER if active else PANEL
            card.configure(bg=background)
            title_label.configure(bg=background)
            card.configure(highlightbackground=accent if active else BORDER)

        def launch(_event=None) -> None:
            self.launch_application(key)

        # Bind the entire button and its children so the whole button is clickable.
        for widget in (card, stripe, title_label):
            widget.bind("<Button-1>", launch)
            widget.bind("<Enter>", lambda _e: set_hover(True))
            widget.bind("<Leave>", lambda _e: set_hover(False))

    def launch_application(self, key: str) -> None:
        # Never start a second panel (or a duplicate of the same one) while a
        # panel is still open.
        if self.active_process is not None and self.active_process.poll() is None:
            return

        filename, display_name = APPLICATIONS[key]
        script_path = BASE_DIR / filename

        if not script_path.is_file():
            messagebox.showerror(
                "Application not found",
                f"The {display_name} file could not be found.\n\n"
                f"Expected location:\n{script_path}\n\n"
                "Please make sure the DBVS Python folder contains this file.",
                parent=self.root,
            )
            return

        try:
            process = subprocess.Popen(
                [python_gui_executable(), str(script_path)],
                cwd=str(BASE_DIR),
                close_fds=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror(
                "Unable to launch application",
                f"Could not start {display_name}.\n\n{exc}",
                parent=self.root,
            )
            return

        self.active_process = process
        self.active_key = key
        if self.status_label is not None:
            self.status_label.configure(text=f"Opening {display_name}...")

        # Give instant feedback first, then step aside while the panel runs.
        self.root.after(HIDE_DELAY_MS, self._hide_for_panel)
        self.root.after(PROCESS_POLL_MS, self._watch_active_process)

    def _hide_for_panel(self) -> None:
        if self.active_process is not None and self.active_process.poll() is None:
            self.root.withdraw()

    def _watch_active_process(self) -> None:
        process = self.active_process
        if process is None:
            return

        code = process.poll()
        if code is None:
            self.root.after(PROCESS_POLL_MS, self._watch_active_process)
            return

        # The panel has closed (EXIT button, protected exit, or a crash):
        # bring the main selection screen back.
        key = self.active_key
        self.active_process = None
        self.active_key = None
        self._show_launcher()

        if code != 0 and key is not None:
            display_name = APPLICATIONS[key][1]
            messagebox.showwarning(
                "Panel closed unexpectedly",
                f"The {display_name} closed unexpectedly (exit code {code}).\n\n"
                "If it does not start, run it from a terminal to see the error:\n"
                f"python {APPLICATIONS[key][0]}",
                parent=self.root,
            )

    def _show_launcher(self) -> None:
        if self.status_label is not None:
            self.status_label.configure(text=FOOTER_TEXT)
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(250, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
        except tk.TclError:
            pass

    def exit_launcher(self) -> None:
        if messagebox.askyesno(
            "Exit DBVS Launcher",
            "Are you sure you want to close the DBVS launcher?",
            parent=self.root,
        ):
            self.root.destroy()


def main() -> None:
    root = tk.Tk()
    DBVSLauncher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
