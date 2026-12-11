"""Shared Indian-tricolour (saffron / white / green) gradient helpers for DBVS.

Purely visual: nothing in this module touches voters, votes, the Arduino
or any other application logic.  Only the standard library (tkinter) is used,
so it works with the existing CustomTkinter windows.

    GradientBar        - horizontal gradient strip through any list of colours
    TricolorBar        - horizontal saffron -> white -> green gradient strip
    GradientText       - text whose letters are coloured with the same gradient
    install_edge_bars  - puts a gradient strip on the top and bottom of a window
    apply_borderless_window  - hides the Windows title bar while keeping dimensions
    ask_borderless_password  - modal password prompt without a Windows title bar
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
import tkinter as tk
import tkinter.font as tkfont

# Official flag colours (used for the bars).
SAFFRON = "#FF9933"
WHITE = "#FFFFFF"
GREEN = "#138808"

# Slightly brighter green used for *text* so it stays readable on dark panels.
TEXT_GREEN = "#2DBE4E"


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    r, g, b = (max(0, min(255, int(round(c)))) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _mix(start: str, end: str, t: float) -> str:
    a = _hex_to_rgb(start)
    b = _hex_to_rgb(end)
    return _rgb_to_hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


def gradient_at(t: float, stops) -> str:
    """Colour at position ``t`` (0..1) along evenly spaced colour ``stops``."""
    stops = list(stops)
    if len(stops) == 1:
        return stops[0]
    t = max(0.0, min(1.0, float(t)))
    scaled = t * (len(stops) - 1)
    index = min(int(scaled), len(stops) - 2)
    return _mix(stops[index], stops[index + 1], scaled - index)


def tricolor_at(t: float, left: str = SAFFRON, middle: str = WHITE, right: str = GREEN) -> str:
    """Colour at position ``t`` (0.0 = saffron end, 0.5 = white, 1.0 = green end)."""
    return gradient_at(t, (left, middle, right))


# Single-hue stripe gradients (dark edge -> bright centre -> dark edge) used on
# the launcher buttons: saffron for Admin, white for Voter, green for Monitoring.
STRIPE_SAFFRON = ("#D96A00", SAFFRON, "#FFC37A", SAFFRON, "#D96A00")
STRIPE_WHITE = ("#9AA7BA", "#E6ECF5", WHITE, "#E6ECF5", "#9AA7BA")
STRIPE_GREEN = ("#0B6B05", GREEN, "#3FCB36", GREEN, "#0B6B05")


class GradientBar(tk.Canvas):
    """A horizontal gradient strip through ``stops`` that fills its width."""

    def __init__(self, parent, stops, height: int = 8, bg: str = "#0b0f14", step: int = 2, **kwargs):
        super().__init__(
            parent,
            height=height,
            bg=bg,
            highlightthickness=0,
            bd=0,
            **kwargs,
        )
        self._stops = tuple(stops)
        self._bar_height = height
        self._step = max(1, int(step))
        self._drawn_width = 0
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _event=None) -> None:
        width = self.winfo_width()
        if width <= 1 or width == self._drawn_width:
            return
        self._drawn_width = width
        self.delete("gradient")
        last = max(1, width - 1)
        for x in range(0, width, self._step):
            self.create_rectangle(
                x,
                0,
                x + self._step,
                self._bar_height,
                fill=gradient_at(x / last, self._stops),
                outline="",
                tags="gradient",
            )


class TricolorBar(GradientBar):
    """A horizontal saffron -> white -> green gradient strip that fills its width."""

    def __init__(self, parent, height: int = 8, bg: str = "#0b0f14", step: int = 2, **kwargs):
        super().__init__(parent, (SAFFRON, WHITE, GREEN), height=height, bg=bg, step=step, **kwargs)


class GradientText(tk.Canvas):
    """Text drawn letter by letter in a saffron -> white -> green gradient.

    ``bg`` must match the colour of the surface the text sits on.
    """

    def __init__(self, parent, text: str, font, bg: str = "#0b0f14", pad: int = 2, **kwargs):
        measure_font = tkfont.Font(font=font)
        widths = [measure_font.measure(ch) for ch in text]
        total = max(1, sum(widths))
        height = measure_font.metrics("linespace") + pad * 2

        super().__init__(
            parent,
            width=total + 4,
            height=height,
            bg=bg,
            highlightthickness=0,
            bd=0,
            **kwargs,
        )

        x = 2
        for ch, w in zip(text, widths):
            centre = (x - 2 + w / 2) / total
            self.create_text(
                x,
                height / 2,
                text=ch,
                anchor="w",
                font=font,
                fill=tricolor_at(centre, right=TEXT_GREEN),
            )
            x += w


def install_edge_bars(window, bg: str = "#0b0f14", height: int = 8):
    """Add a gradient strip along the top and bottom edge of ``window``.

    Call this BEFORE the window's main content is packed so the strips reserve
    their space first.  Returns ``(top_bar, bottom_bar)``.
    """
    top = TricolorBar(window, height=height, bg=bg)
    top.pack(side="top", fill="x")
    bottom = TricolorBar(window, height=height, bg=bg)
    bottom.pack(side="bottom", fill="x")
    return top, bottom


def get_monitor_rect(window, work_area: bool = False) -> tuple[int, int, int, int]:
    """Return ``(x, y, width, height)`` for the monitor containing ``window``.

    On Windows with DPI awareness enabled (used by CustomTkinter), Win32
    monitor coordinates match physical pixels and avoid Tk's pre-DPI-aware
    screen size cache.
    """
    if sys.platform == "win32":
        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.wintypes.DWORD),
                ("rcMonitor", ctypes.wintypes.RECT),
                ("rcWork", ctypes.wintypes.RECT),
                ("dwFlags", ctypes.wintypes.DWORD),
            ]

        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
            monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                rect = info.rcWork if work_area else info.rcMonitor
                width = max(1, rect.right - rect.left)
                height = max(1, rect.bottom - rect.top)
                return rect.left, rect.top, width, height

            if work_area:
                rect = ctypes.wintypes.RECT()
                if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
                    return rect.left, rect.top, max(1, rect.right - rect.left), max(1, rect.bottom - rect.top)

            return 0, 0, max(1, user32.GetSystemMetrics(0)), max(1, user32.GetSystemMetrics(1))
        except Exception:
            pass

    return 0, 0, max(1, window.winfo_screenwidth()), max(1, window.winfo_screenheight())


def apply_borderless_window(window, fullscreen: bool = False) -> None:
    """Hide the OS title bar and size ``window`` cleanly to the screen or work area.

    Uses ``overrideredirect(True)`` without combining it with Tk's native
    ``-fullscreen`` or ``zoomed`` states, which conflict on Windows.
    """
    x, y, width, height = get_monitor_rect(window, work_area=not fullscreen)
    window.overrideredirect(True)
    geometry_str = f"{width}x{height}+{x}+{y}"
    if sys.platform == "win32":
        # Bypass CustomTkinter's geometry scaling wrapper because Win32 monitor
        # dimensions are already in physical pixels.
        if isinstance(window, tk.Tk):
            tk.Tk.geometry(window, geometry_str)
        elif isinstance(window, tk.Toplevel):
            tk.Toplevel.geometry(window, geometry_str)
        else:
            window.geometry(geometry_str)
    else:
        window.geometry(geometry_str)
    window.bind("<F11>", lambda _event: "break")


def ask_borderless_password(
    parent,
    title: str,
    prompt: str,
    show: str = "*",
) -> str | None:
    """Show a modal password prompt without a Windows title bar.

    Uses a ``tk.Toplevel`` attached to ``parent`` (never creating another
    ``tk.Tk`` root) and preserves OK/Return submission and Cancel/Escape.
    """
    result: dict[str, str | None] = {"value": None}

    dialog = tk.Toplevel(parent)
    dialog.withdraw()
    dialog.overrideredirect(True)
    dialog.configure(bg="#121c2b", highlightthickness=1, highlightbackground="#334155")

    tk.Label(
        dialog,
        text=title,
        font=("Arial", 14, "bold"),
        fg="#f8fafc",
        bg="#121c2b",
    ).pack(padx=26, pady=(18, 4))

    tk.Label(
        dialog,
        text=prompt,
        font=("Arial", 11),
        fg="#cbd5e1",
        bg="#121c2b",
    ).pack(padx=26, pady=(0, 10))

    entry = tk.Entry(
        dialog,
        show=show,
        font=("Arial", 13),
        width=26,
        justify="center",
        bg="#0f172a",
        fg="#f8fafc",
        insertbackground="#f8fafc",
        relief="flat",
        highlightthickness=1,
        highlightbackground="#475569",
        highlightcolor="#3b82f6",
    )
    entry.pack(padx=26, pady=(0, 16), ipady=6)

    def submit(_event=None) -> str:
        result["value"] = entry.get()
        dialog.destroy()
        return "break"

    def cancel(_event=None) -> str:
        result["value"] = None
        dialog.destroy()
        return "break"

    buttons = tk.Frame(dialog, bg="#121c2b")
    buttons.pack(pady=(0, 18))

    tk.Button(
        buttons,
        text="OK",
        width=10,
        font=("Arial", 11, "bold"),
        command=submit,
        bg="#2563eb",
        fg="#ffffff",
        activebackground="#1d4ed8",
        activeforeground="#ffffff",
        relief="flat",
        bd=0,
        cursor="hand2",
        pady=5,
    ).pack(side="left", padx=6)

    tk.Button(
        buttons,
        text="Cancel",
        width=10,
        font=("Arial", 11, "bold"),
        command=cancel,
        bg="#334155",
        fg="#ffffff",
        activebackground="#475569",
        activeforeground="#ffffff",
        relief="flat",
        bd=0,
        cursor="hand2",
        pady=5,
    ).pack(side="left", padx=6)

    dialog.bind("<Return>", submit)
    dialog.bind("<Escape>", cancel)
    dialog.protocol("WM_DELETE_WINDOW", cancel)

    dialog.update_idletasks()
    dw = dialog.winfo_reqwidth()
    dh = dialog.winfo_reqheight()

    parent_visible = False
    try:
        parent_visible = parent is not None and bool(parent.winfo_viewable())
    except tk.TclError:
        parent_visible = False

    if parent_visible:
        px = parent.winfo_rootx() + (parent.winfo_width() - dw) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - dh) // 2
        dialog.transient(parent)
    else:
        mx, my, mw, mh = get_monitor_rect(parent, work_area=True)
        px = mx + (mw - dw) // 2
        py = my + (mh - dh) // 2

    geom = f"{dw}x{dh}+{max(0, px)}+{max(0, py)}"
    if sys.platform == "win32":
        tk.Toplevel.geometry(dialog, geom)
    else:
        dialog.geometry(geom)

    dialog.deiconify()
    dialog.lift()
    if not parent_visible:
        # Ensure startup prompt appears above the launcher while it withdraws.
        try:
            dialog.attributes("-topmost", True)
            dialog.after(250, lambda: dialog.winfo_exists() and dialog.attributes("-topmost", False))
        except tk.TclError:
            pass
    try:
        dialog.grab_set()
    except tk.TclError:
        pass
    dialog.focus_force()
    entry.focus_set()

    try:
        dialog.wait_window()
    except tk.TclError:
        pass

    return result["value"]
