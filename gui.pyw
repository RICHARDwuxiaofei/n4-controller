"""MBox-N4 桌面控制面板与设备预览。"""

from __future__ import annotations

from collections import deque
import copy
import ctypes
from functools import lru_cache
import io
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.font import Font
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from app import N4App, build_key_tile_spec
from src.actions import (
    ACCENT_PRESETS,
    CODING_TOOLS,
    build_coding_pages,
    coding_phrase_presets,
    slot_from_action_def,
    KEY_ACTIONS,
    KEY_ACTION_MAP,
    KEY_TEXT_MODES,
    KNOB_ACTIONS,
    KNOB_ACTION_MAP,
    empty_slot,
    ensure_profiles,
    is_player_page,
    build_utility_knob_spec,
)
from src.config import load_config, write_personal_config
from src.glyphs import brand_icon, glyph
from src.renderer import render_coding_strip, render_key_tile, render_strip_meter
from src.win32_tray import SingleInstanceLock, Win32TrayIcon, build_app_icon

WINDOW_TITLE = "MBox-N4 控制面板"

BG = "#141318"
NAV_BG = "#1c1b21"
SURFACE = "#211f27"
SURFACE_ALT = "#2c2933"
BORDER = "#49454f"
INPUT_BG = "#302d38"
INPUT_FOCUS = "#d0bcff"
FG = "#e8e0ee"
MUTED_FG = "#cac4d0"
DIM_FG = "#b7aebf"
ACCENT = "#d0bcff"
ACCENT_HOVER = "#e3d6ff"
ACCENT_FG = "#381e72"
SECONDARY_CONTAINER = "#4a405f"
ON_SECONDARY_CONTAINER = "#e8def8"

GREEN = "#a9d8ba"
YELLOW = "#f3cb84"
RED = "#f2b8b5"
DECK = "#1c1b24"
RAIL = "#1c1b21"

FONT = "Microsoft YaHei UI"
F_BASE = (FONT, 10)
F_SMALL = (FONT, 9)
F_BOLD = (FONT, 10, "bold")
F_TITLE = (FONT, 24)
F_SECTION = (FONT, 10, "bold")
F_STATE = (FONT, 10, "bold")


def _enable_dpi_awareness() -> None:
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _enable_dark_titlebar(root: tk.Tk) -> None:
    if os.name != "nt":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            return
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


@lru_cache(maxsize=128)
def _rounded_image(width: int, height: int, radius: int, fill: str, outline: str | None = None,
                   segment: str = "") -> Image.Image:
    shape = Image.new("RGBA", (width * 2, height * 2))
    draw = ImageDraw.Draw(shape)
    bounds = (0, 0, width * 2 - 1, height * 2 - 1)
    draw.rounded_rectangle(bounds, radius=radius * 2, fill=fill, outline=outline, width=2)
    if segment:
        left, right = (width, bounds[2]) if segment == "start" else (0, width)
        draw.rectangle((left, 0, right, bounds[3]), fill=fill)
        if outline:
            draw.line((left, 0, right, 0), fill=outline, width=2)
            draw.line((left, bounds[3] - 1, right, bounds[3] - 1), fill=outline, width=2)
            if segment == "start":
                draw.line((right, 0, right, bounds[3]), fill=outline, width=2)
    return shape.resize((width, height), Image.Resampling.LANCZOS)


class MaterialSurface(tk.Frame):
    def __init__(self, parent, fill: str, radius: int, *, padx=12, pady=9, outline=None):
        super().__init__(parent, bg=parent.cget("bg"), bd=0)
        self._fill, self._radius, self._outline = fill, radius, outline
        self._backdrop = tk.Label(self, bg=self.cget("bg"), bd=0)
        self._backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=fill, bd=0)
        self.body.pack(fill="both", expand=True, padx=padx, pady=pady)
        self.bind("<Configure>", self._draw)

    def _draw(self, event) -> None:
        if event.width > 1 and event.height > 1:
            shape = _rounded_image(event.width, event.height, self._radius, self._fill, self._outline)
            self._surface_photo = ImageTk.PhotoImage(shape, master=self)
            self._backdrop.configure(image=self._surface_photo)


class RoundedSlot(tk.Frame):
    def __init__(self, parent, radius: int):
        super().__init__(parent, bg=parent.cget("bg"), bd=0, highlightthickness=0)
        self._radius = radius
        self._selected = False
        self._last = None
        self.rim = tk.Label(self, bg=self.cget("bg"), bd=0, highlightthickness=0)
        self.rim.place(x=0, y=0, relwidth=1, relheight=1)
        self.bind("<Configure>", self._draw_rim)

    def _draw_rim(self, _event=None):
        w, h = self.winfo_width(), self.winfo_height()
        state = (w, h, self._selected)
        if w < 2 or h < 2 or self._last == state:
            return
        bg = self.cget("bg")
        self._rim_photo = ImageTk.PhotoImage(
            _rounded_image(w, h, min(self._radius, w // 2, h // 2), bg, ACCENT if self._selected else None),
            master=self,
        )
        self.rim.configure(image=self._rim_photo)
        self._last = state

    def set_selected(self, selected: bool):
        self._selected = selected
        self._draw_rim()


class MaterialButton(tk.Canvas):
    _STYLES = {
        "default": (SECONDARY_CONTAINER, "#58506b", ON_SECONDARY_CONTAINER),
        "accent": (ACCENT, ACCENT_HOVER, ACCENT_FG),
        "subtle": ("", "#3b3545", ACCENT),
        "danger": ("", "#4b3036", RED),
        "seg_off": ("", "#3b3545", MUTED_FG),
        "seg_on": (SECONDARY_CONTAINER, "#58506b", ON_SECONDARY_CONTAINER),
        "nav_off": ("", "#3b3545", MUTED_FG),
        "nav_on": (SECONDARY_CONTAINER, "#58506b", ON_SECONDARY_CONTAINER),
    }

    def __init__(self, parent, text="", command=None, kind="default", anchor="center",
                 padx=12, pady=5, font=None, icon="", segment=""):
        self._kind = kind
        self._command = command
        self._text, self._anchor = text, anchor
        self._padx, self._pady = padx, pady
        self._icon, self._segment = icon, segment
        self._font = Font(root=parent, font=font or F_BOLD)
        self._hover = False
        super().__init__(parent, bg=parent.cget("bg"), cursor="hand2", bd=0,
                         highlightthickness=0, takefocus=True)
        self._measure()
        self.bind("<Configure>", self._draw)
        self.bind("<FocusIn>", self._draw)
        self.bind("<FocusOut>", self._draw)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._on_click)
        self.bind("<Return>", self._on_click)
        self.bind("<space>", self._on_click)

    def _measure(self) -> None:
        super().configure(width=self._font.measure(self._text) + 2 * self._padx + (25 if self._icon else 0),
                          height=max(16, self._font.metrics("linespace") + 2 * self._pady))

    def _draw(self, _event=None) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        if width < 2 or height < 2:
            return
        self.delete("all")
        fill, hover, fg = self._STYLES[self._kind]
        focused = self.focus_get() == self
        fill = (hover if self._hover else fill) or self.cget("bg")
        outline = ACCENT if focused else BORDER if self._segment else None
        shape = _rounded_image(width, height, height // 2, fill, outline, self._segment)
        self._button_photo = ImageTk.PhotoImage(shape, master=self)
        self.create_image(0, 0, image=self._button_photo, anchor="nw")
        if self._icon:
            self._icon_photo = ImageTk.PhotoImage(glyph(self._icon, 19, fg), master=self)
            self.create_image(self._padx, height / 2, image=self._icon_photo, anchor="w")
        x = self._padx + (25 if self._icon else 0) if self._anchor == "w" else width / 2
        self.create_text(x, height / 2, text=self._text, font=self._font, fill=fg, anchor=self._anchor)

    def _set_hover(self, value: bool) -> None:
        self._hover = value
        self._draw()

    def _on_click(self, _event) -> None:
        if self._command:
            self._command()

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self._draw()

    def set_text(self, text: str) -> None:
        if self._text != text:
            self._text = text
            self._measure()
            self._draw()

    def cget(self, key):
        return self._text if key == "text" else super().cget(key)


class StatusDot(tk.Canvas):
    def __init__(self, parent, bg=SURFACE, size=8):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self._oval = self.create_oval(1, 1, size - 1, size - 1, fill=MUTED_FG, outline="")

    def set(self, color: str) -> None:
        self.itemconfigure(self._oval, fill=color)


class SettingSurface(MaterialSurface):
    def __init__(self, parent):
        super().__init__(parent, SURFACE, 20, padx=6, pady=6)
        self._row_count = 0

    def add_row(self, title: str, subtitle: str = "", right_builder=None, *, vertical: bool = False) -> tk.Frame:
        if self._row_count > 0:
            tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x", padx=16)
        self._row_count += 1

        row = tk.Frame(self.body, bg=SURFACE)
        row.pack(fill="x", padx=16, pady=10)

        if vertical:
            tk.Label(row, text=title, bg=SURFACE, fg=FG, font=F_BASE, anchor="w").pack(fill="x")
            if subtitle:
                tk.Label(row, text=subtitle, bg=SURFACE, fg=MUTED_FG, font=F_SMALL, anchor="w").pack(fill="x", pady=(2, 0))
            if right_builder is not None:
                body = tk.Frame(row, bg=SURFACE)
                body.pack(fill="x", pady=(8, 0))
                right_builder(body)
        else:
            row.columnconfigure(0, weight=1, minsize=180)
            row.columnconfigure(1, weight=0)
            left = tk.Frame(row, bg=SURFACE)
            left.grid(row=0, column=0, sticky="ew", padx=(0, 16))
            tk.Label(left, text=title, bg=SURFACE, fg=FG, font=F_BASE, anchor="w").pack(fill="x")
            if subtitle:
                tk.Label(left, text=subtitle, bg=SURFACE, fg=MUTED_FG, font=F_SMALL, anchor="w").pack(fill="x", pady=(2, 0))
            if right_builder is not None:
                right = tk.Frame(row, bg=SURFACE)
                right.grid(row=0, column=1, sticky="e")
                right_builder(right)
        return row


class _MaterialField(tk.Frame):
    """Antialiased field chrome around an unchanged native input control."""

    def __init__(self, parent):
        super().__init__(parent, bg=parent.cget("bg"), bd=0, highlightthickness=0)
        self._skin_key = None
        self._field_focused = False
        self._backdrop = tk.Label(self, bg=self.cget("bg"), bd=0, highlightthickness=0)
        self._backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        self.bind("<Configure>", self._paint)

    def _add_control(self, control, *, pady):
        control.pack(fill="x", padx=9, pady=pady)
        control.bind("<FocusIn>", lambda _event: self._set_field_focus(True), add="+")
        control.bind("<FocusOut>", lambda _event: self._set_field_focus(False), add="+")
        self._backdrop.bind("<Button-1>", lambda _event: control.focus_set())

    def _set_field_focus(self, focused: bool) -> None:
        self._field_focused = focused
        self._paint()

    def _paint(self, _event=None) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        key = (width, height, self._field_focused)
        if width < 2 or height < 2 or key == self._skin_key:
            return
        radius = min(10, width // 2, height // 2)
        outline = INPUT_FOCUS if self._field_focused else BORDER
        shape = _rounded_image(width, height, radius, INPUT_BG, outline)
        self._frame_photo = ImageTk.PhotoImage(shape, master=self)
        self._backdrop.configure(image=self._frame_photo)
        self._skin_key = key


class MaterialEntry(_MaterialField):
    def __init__(self, parent, variable: tk.Variable, show: str | None = None, width: int = 24):
        super().__init__(parent)
        self.entry = tk.Entry(
            self, textvariable=variable, show=show or "", width=width,
            bg=INPUT_BG, fg=FG, insertbackground=FG, relief="flat", bd=0,
            highlightthickness=0, font=F_BASE, selectbackground=ACCENT, selectforeground=ACCENT_FG,
        )
        self._add_control(self.entry, pady=5)


class MaterialCombobox(_MaterialField):
    def __init__(self, parent, *, textvariable, values=(), width=1):
        super().__init__(parent)
        self.combo = ttk.Combobox(
            self, textvariable=textvariable, values=values, width=width,
            state="readonly", style="MaterialField.TCombobox", font=F_BASE,
        )
        self._add_control(self.combo, pady=4)

    def current(self) -> int:
        return self.combo.current()


class Toggle(tk.Canvas):
    W, H = 48, 27

    def __init__(self, parent, variable: tk.BooleanVar, bg=SURFACE):
        super().__init__(parent, width=self.W, height=self.H, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2", takefocus=True)
        self.var = variable
        self.bind("<Button-1>", lambda _e: self.var.set(not self.var.get()))
        self.bind("<space>", lambda _e: self.var.set(not self.var.get()))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self.var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        on = bool(self.var.get())
        fill = ACCENT if on else SURFACE_ALT
        outline = ACCENT if on or self.focus_get() == self else DIM_FG
        r = self.H // 2
        self._switch_photo = ImageTk.PhotoImage(_rounded_image(self.W, self.H, r, fill, outline), master=self)
        self.create_image(0, 0, image=self._switch_photo, anchor="nw")
        cx = self.W - r if on else r
        knob_col = ACCENT_FG if on else DIM_FG
        knob_r = 9 if on else 6
        self.create_oval(cx - knob_r, r - knob_r, cx + knob_r, r + knob_r, fill=knob_col, outline="")


class MaterialSlider(tk.Canvas):
    WIDTH, HEIGHT, INSET = 180, 24, 9

    def __init__(self, parent, variable: tk.IntVar, lower: int, upper: int):
        super().__init__(parent, width=self.WIDTH, height=self.HEIGHT, bg=SURFACE, bd=0,
                         highlightthickness=0, takefocus=True, cursor="hand2")
        self.var, self.lower, self.upper = variable, lower, upper
        self.bind("<Button-1>", self._seek)
        self.bind("<B1-Motion>", self._seek)
        self.bind("<Left>", lambda _event: self._change(-1))
        self.bind("<Right>", lambda _event: self._change(1))
        self.bind("<FocusIn>", self._draw)
        self.bind("<FocusOut>", self._draw)
        variable.trace_add("write", self._draw)
        self._draw()

    def _change(self, by: int) -> None:
        self.var.set(min(self.upper, max(self.lower, self.var.get() + by)))

    def _seek(self, event) -> None:
        self.focus_set()
        fraction = (event.x - self.INSET) / (self.WIDTH - 2 * self.INSET)
        target = self.lower + round(fraction * (self.upper - self.lower))
        self.var.set(min(self.upper, max(self.lower, target)))

    def _draw(self, *_args) -> None:
        self.delete("all")
        x0, x1, y = self.INSET, self.WIDTH - self.INSET, self.HEIGHT // 2
        position = (self.var.get() - self.lower) / (self.upper - self.lower)
        thumb = x0 + max(0, min(1, position)) * (x1 - x0)
        self.create_line(x0, y, x1, y, fill=SECONDARY_CONTAINER, width=5, capstyle="round")
        self.create_line(x0, y, thumb, y, fill=ACCENT, width=5, capstyle="round")
        if self.focus_get() == self:
            self.create_oval(thumb - 10, y - 10, thumb + 10, y + 10, outline=ACCENT)
        self.create_oval(thumb - 7, y - 7, thumb + 7, y + 7, fill=ACCENT, outline="")


class ScrollablePage(tk.Frame):
    def __init__(self, parent, bg=BG):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vbar.pack(side="right", fill="y")
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win_id, width=e.width))
        self.winfo_toplevel().bind("<MouseWheel>", self._on_wheel, add="+")

    def _on_wheel(self, event) -> None:
        widget = event.widget
        while widget is not None and widget is not self:
            widget = widget.master
        if widget is None:
            return
        top, bottom = self.vbar.get()
        if top == 0.0 and bottom == 1.0:
            return
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


class N4ControlGUI:
    def __init__(self, *, start_minimized: bool = False, start_player: bool = False,
                 start_coding: bool = False) -> None:
        _enable_dpi_awareness()
        self.cfg = ensure_profiles(load_config())
        self.stop_event = threading.Event()
        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.log_lines: deque[str] = deque(maxlen=150)

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(WINDOW_TITLE)
        self.root.geometry("1160x810")
        self.root.minsize(850, 580)
        self.root.configure(bg=BG)
        self.root.bind("<Map>", self._on_window_map, add="+")

        try:
            self.root.iconbitmap(str(build_app_icon()))
        except Exception:
            pass

        self._apply_theme()

        # 编辑器状态：当前选中槽位 ('key'|'knob', 1..10|1..4)、剪贴板、拖拽上下文
        self.selected_slot: tuple[str, int] = ("key", 1)
        self._clipboard_slot: tuple[str, dict[str, Any]] | None = None
        self._drag_data: dict[str, Any] | None = None
        self._drag_ghost: tk.Toplevel | None = None
        self._palette_mode: str = "key"  # 'key' | 'knob'
        self._preview_scale: tuple[int, int] = (78, 48)
        self._photo_refs: dict[str, ImageTk.PhotoImage] = {}
        self._preview_slots: dict[str, tuple] = {}
        self._resize_pending = None
        self._built_views = {"editor"}
        self._palette_loaded = False
        self._glyph_refs: dict[tuple[str, int, str], ImageTk.PhotoImage] = {}

        self.n4_app = N4App(
            config=self.cfg,
            on_snapshot=lambda snap: self.ui_queue.put(("snapshot", snap)),
            on_log=lambda line: self.ui_queue.put(("log", line)),
        )
        if start_player or start_coding:
            pages = self._display_pages()
            self.n4_app.page = next(
                (i for i, page in enumerate(pages)
                 if (page.get("role") == "coding" or page["name"].strip() == "写代码"
                     if start_coding else is_player_page(page))), 0)
        self._last_snap: dict[str, Any] = self.n4_app.get_snapshot(read_audio=False)

        self._build_ui()
        self._refresh_profile_list()
        self._load_inspector_for_selection()

        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        self.tray = Win32TrayIcon(
            tooltip="MBox-N4 控制面板",
            on_show=lambda: self.ui_queue.put(("show", None)),
            on_toggle_pause=lambda: self.ui_queue.put(("toggle_pause", None)),
            on_reconnect=lambda: self.ui_queue.put(("reconnect", None)),
            on_quit=lambda: self.ui_queue.put(("quit", None)),
            is_paused=lambda: self.n4_app.paused,
        )
        self.tray.start()

        self.worker = threading.Thread(
            target=self.n4_app.run,
            kwargs={"stop_event": self.stop_event},
            name="n4-device-worker",
            daemon=True,
        )
        self.worker.start()

        self._render_snapshot(self._last_snap, draw_preview=False)
        if not start_minimized:
            self.root.after_idle(self._reveal_window)
        self.root.after(100, self._poll_ui_queue)

    def _on_window_map(self, event) -> None:
        if event.widget is self.root:
            _enable_dark_titlebar(self.root)
            if self._current_view == "editor" and not self._preview_slots:
                self._render_preview_images(self._last_snap)
            if not self._palette_loaded:
                self.root.after(120, self._prime_palette)

    def _prime_palette(self) -> None:
        if not self._palette_loaded and self.root.winfo_viewable():
            self._refresh_palette_list()

    def _reveal_window(self) -> None:
        # Prepare the first content frame while hidden instead of displaying a
        # blank Tk window during widget setup or waiting on hardware.
        if self._current_view == "editor":
            self._render_preview_images(self._last_snap)
        if not self.root.winfo_viewable():
            self.root.update_idletasks()
        _enable_dark_titlebar(self.root)
        self.root.deiconify()

    # ------------------------------------------------------------ 基础样式

    def _apply_theme(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Vertical.TScrollbar",
            background=BORDER, troughcolor=BG, bordercolor=BG,
            arrowcolor=MUTED_FG, lightcolor=BORDER, darkcolor=BORDER,
            width=10, arrowsize=9,
        )
        style.map("Vertical.TScrollbar", background=[("active", "#797184")])
        style.configure(
            "TCombobox",
            fieldbackground=INPUT_BG, background=SURFACE_ALT, foreground=FG,
            arrowcolor=MUTED_FG, bordercolor=BORDER, lightcolor=INPUT_BG, darkcolor=INPUT_BG,
            padding=(8, 4),
        )
        style.map("TCombobox", fieldbackground=[("readonly", INPUT_BG)], foreground=[("readonly", FG)])
        style.configure("MaterialField.TCombobox", fieldbackground=INPUT_BG, background=INPUT_BG,
                        foreground=FG, arrowcolor=MUTED_FG, bordercolor=INPUT_BG,
                        lightcolor=INPUT_BG, darkcolor=INPUT_BG, relief="flat",
                        borderwidth=0, padding=0)
        style.map("MaterialField.TCombobox", fieldbackground=[("readonly", INPUT_BG)],
                  background=[("readonly", INPUT_BG)], bordercolor=[("focus", INPUT_BG)],
                  lightcolor=[("focus", INPUT_BG)], darkcolor=[("focus", INPUT_BG)])
        self.root.option_add("*TCombobox*Listbox.background", SURFACE)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", SURFACE_ALT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", ACCENT)

    def _glyph_photo(self, name: str, size: int, color: str) -> ImageTk.PhotoImage:
        key = (name, size, color)
        if key not in self._glyph_refs:
            self._glyph_refs[key] = ImageTk.PhotoImage(glyph(*key), master=self.root)
        return self._glyph_refs[key]

    # ------------------------------------------------------------ 整体框架：左导航 + 配置档 / 主区 / 右侧动作库

    def _build_ui(self) -> None:
        # ---- 左侧导航与配置档栏
        sidebar = tk.Frame(self.root, bg=NAV_BG, width=178)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        tk.Frame(self.root, bg=BORDER, width=1).pack(side="left", fill="y")

        brand = tk.Frame(sidebar, bg=NAV_BG)
        brand.pack(fill="x", padx=16, pady=(22, 27))
        self._brand_photo = ImageTk.PhotoImage(brand_icon(33), master=self.root)
        tk.Label(brand, image=self._brand_photo, bg=NAV_BG, bd=0).pack(side="left", padx=(0, 8))
        tk.Label(brand, text="MBox N4", bg=NAV_BG, fg=FG, font=(FONT, 13, "bold"), anchor="w").pack(side="left")

        self.nav_items: dict[str, MaterialButton] = {}
        for key, text in (("editor", "面板编辑"), ("settings", "全局设置"), ("logs", "运行日志")):
            self._add_nav_item(sidebar, key, text)

        # 配置档（Profile）区块（参考 StreamDock 左栏配置档切换与 + / -）
        tk.Frame(sidebar, bg=BORDER, height=1).pack(fill="x", padx=14, pady=(12, 10))
        prof_head = tk.Frame(sidebar, bg=NAV_BG)
        prof_head.pack(fill="x", padx=16, pady=(0, 6))
        tk.Label(prof_head, text="配置档", bg=NAV_BG, fg=MUTED_FG, font=F_SMALL).pack(side="left")
        MaterialButton(prof_head, text="－", command=self._delete_profile, kind="subtle", padx=6, pady=1, font=F_SMALL).pack(side="right")
        MaterialButton(prof_head, text="＋", command=self._add_profile, kind="subtle", padx=6, pady=1, font=F_SMALL).pack(side="right", padx=(0, 2))

        self.profile_list_frame = tk.Frame(sidebar, bg=NAV_BG)
        self.profile_list_frame.pack(fill="both", expand=True, padx=10)

        # 左侧底部：简要硬件状态 + 快捷操作
        tk.Frame(sidebar, bg=BORDER, height=1).pack(side="bottom", fill="x", padx=14, pady=(0, 8))
        actions = tk.Frame(sidebar, bg=NAV_BG)
        actions.pack(side="bottom", fill="x", padx=10, pady=(0, 10))

        status_strip = MaterialSurface(actions, SURFACE_ALT, 15, padx=11, pady=8)
        status_strip.pack(fill="x", pady=(0, 8))
        row_s = status_strip.body
        self.side_dev_dot = StatusDot(row_s, bg=SURFACE_ALT)
        self.side_dev_dot.pack(side="left", padx=(0, 7))
        self.side_dev_lbl = tk.Label(row_s, text="连接中…", bg=SURFACE_ALT, fg=FG, font=F_SMALL, anchor="w")
        self.side_dev_lbl.pack(side="left", fill="x", expand=True)

        self.btn_pause = MaterialButton(actions, text="暂停接管", command=self.toggle_pause, kind="default")
        self.btn_pause.pack(fill="x", pady=(0, 4))
        MaterialButton(actions, text="重新连接设备", command=self.reconnect_device, kind="subtle", anchor="w").pack(fill="x")
        MaterialButton(actions, text="隐藏到托盘", command=self.hide_to_tray, kind="subtle", anchor="w").pack(fill="x")
        MaterialButton(actions, text="退出程序", command=self.quit_app, kind="danger", anchor="w").pack(fill="x")

        # ---- 右侧主容器
        self.main_pane = tk.Frame(self.root, bg=BG)
        self.main_pane.pack(side="left", fill="both", expand=True)

        # 异常横幅
        self.alert_frame = tk.Frame(self.main_pane, bg="#392225", highlightbackground="#6E3B40", highlightthickness=1)
        tk.Frame(self.alert_frame, bg=RED, width=3).pack(side="left", fill="y")
        self.alert_label = tk.Label(
            self.alert_frame, text="", bg="#392225", fg="#FFD4D8", font=F_BASE,
            anchor="w", justify="left", padx=12, pady=7, wraplength=640,
        )
        self.alert_label.pack(side="left", fill="x", expand=True)

        self.page_host = tk.Frame(self.main_pane, bg=BG)
        self.page_host.pack(fill="both", expand=True)
        self.tabs = self.page_host

        self.tab_editor = tk.Frame(self.page_host, bg=BG)
        self.tab_settings = tk.Frame(self.page_host, bg=BG)
        self.tab_logs = tk.Frame(self.page_host, bg=BG)
        self.pages = {"editor": self.tab_editor, "settings": self.tab_settings, "logs": self.tab_logs}

        self._build_editor_tab()

        self.main_pane.bind("<Configure>", self._on_main_resize)
        self.show_view("editor")

    def _add_nav_item(self, parent, key: str, text: str) -> None:
        item = MaterialButton(parent, text=text, kind="nav_off", command=lambda: self.show_view(key),
                              icon=key, anchor="w", padx=15, pady=10)
        item.pack(fill="x", padx=11, pady=2)
        self.nav_items[key] = item

    def show_view(self, key: str) -> None:
        if key not in self._built_views:
            if key == "settings":
                self._build_settings_tab()
                self._load_global_settings_form()
            else:
                self._build_logs_tab()
            self._built_views.add(key)
        self._current_view = key
        for k, frame in self.pages.items():
            frame.pack_forget()
            self.nav_items[k].set_kind("nav_on" if k == key else "nav_off")
        self.pages[key].pack(fill="both", expand=True)
        if key == "logs":
            self._refresh_logs()
        if key == "editor" and self.root.winfo_viewable():
            self._render_snapshot(self._last_snap)
            self._prime_palette()

    # ------------------------------------------------------------ 左侧 Profile 切换与增删

    def _current_profile_idx(self) -> int:
        idx = int(self.cfg.get("active_profile", 0))
        if not 0 <= idx < len(self.cfg["profiles"]):
            idx = 0
            self.cfg["active_profile"] = 0
        return idx

    def _refresh_profile_list(self) -> None:
        for child in self.profile_list_frame.winfo_children():
            child.destroy()
        cur = self._current_profile_idx()
        for idx, prof in enumerate(self.cfg["profiles"]):
            active = (idx == cur)
            bg = SURFACE if active else NAV_BG
            row = tk.Frame(self.profile_list_frame, bg=bg, cursor="hand2")
            row.pack(fill="x", pady=1)
            dot = tk.Label(row, text="●" if active else "○", bg=bg,
                           fg=ACCENT if active else DIM_FG, font=(FONT, 8), padx=6)
            dot.pack(side="left")
            lbl = tk.Label(row, text=prof["name"], bg=bg,
                           fg=FG if active else MUTED_FG, font=F_SMALL, anchor="w", pady=5)
            lbl.pack(side="left", fill="x", expand=True)
            for w in (row, dot, lbl):
                w.bind("<Button-1>", lambda _e, i=idx: self._select_profile(i))
                w.bind("<Double-Button-1>", lambda _e, i=idx: self._rename_profile(i))

    def _select_profile(self, idx: int) -> None:
        self.cfg["active_profile"] = idx
        self._persist_profiles(page_override=0)
        self._refresh_profile_list()
        self._rebuild_page_tabs()
        self._load_inspector_for_selection()

    def _add_profile(self) -> None:
        name = simpledialog.askstring("新建配置档", "请输入配置档名称：", parent=self.root)
        if not name or not name.strip():
            return
        new_prof = copy.deepcopy(self.cfg["profiles"][self._current_profile_idx()])
        new_prof["name"] = name.strip()
        self.cfg["profiles"].append(new_prof)
        self.cfg["active_profile"] = len(self.cfg["profiles"]) - 1
        self._persist_profiles(page_override=0)
        self._refresh_profile_list()
        self._rebuild_page_tabs()
        self._load_inspector_for_selection()

    def _rename_profile(self, idx: int) -> None:
        old = self.cfg["profiles"][idx]["name"]
        name = simpledialog.askstring("重命名配置档", "新名称：", initialvalue=old, parent=self.root)
        if not name or not name.strip():
            return
        self.cfg["profiles"][idx]["name"] = name.strip()
        self._persist_profiles()
        self._refresh_profile_list()

    def _delete_profile(self) -> None:
        if len(self.cfg["profiles"]) <= 1:
            messagebox.showinfo("提示", "至少需要保留一个配置档。")
            return
        idx = self._current_profile_idx()
        name = self.cfg["profiles"][idx]["name"]
        if not messagebox.askyesno("删除配置档", f"确认删除配置档「{name}」吗？"):
            return
        self.cfg["profiles"].pop(idx)
        self.cfg["active_profile"] = max(0, idx - 1)
        self._persist_profiles(page_override=0)
        self._refresh_profile_list()
        self._rebuild_page_tabs()
        self._load_inspector_for_selection()

    # ------------------------------------------------------------ 核心界面：面板编辑器（左画布 + 底属性 + 右动作库）

    def _build_editor_tab(self) -> None:
        palette_pane = tk.Frame(self.tab_editor, bg=RAIL, width=246)
        palette_pane.pack(side="right", fill="y")
        palette_pane.pack_propagate(False)
        tk.Frame(self.tab_editor, bg=BORDER, width=1).pack(side="right", fill="y")
        self._build_palette_pane(palette_pane)

        # 中间区域：上 = 状态摘要条 + 面板画布；下 = 槽位属性检查器
        center = tk.Frame(self.tab_editor, bg=BG)
        center.pack(side="left", fill="both", expand=True)
        self._center_editor_pane = center

        # 顶部精简状态摘要条（一行展示设备/OBS/Discord状态，不占用大片画布空间）
        top_bar = tk.Frame(center, bg=BG)
        top_bar.pack(fill="x")

        bar_in = tk.Frame(top_bar, bg=BG)
        bar_in.pack(fill="x", padx=22, pady=(16, 8))
        bar_in.columnconfigure(0, weight=1)
        self.lbl_top_profile = tk.Label(bar_in, text="默认方案", bg=BG, fg=DIM_FG, font=F_SMALL, anchor="w")
        self.lbl_top_profile.grid(row=0, column=0, sticky="ew")
        title_line = tk.Frame(bar_in, bg=BG)
        title_line.grid(row=1, column=0, sticky="w")
        self.lbl_top_title = tk.Label(title_line, text="面板编辑", bg=BG, fg=FG, font=F_TITLE, anchor="w")
        self.lbl_top_title.pack(side="left")
        self.lbl_top_title.bind("<Button-1>", lambda _e: self._rename_current_page())
        self.btn_rename = MaterialButton(title_line, text="改名", kind="subtle",
                                         command=self._rename_current_page, padx=8, pady=4)
        self.btn_rename.pack(side="left", padx=8)

        status = MaterialSurface(bar_in, SURFACE, 15, padx=11, pady=6)
        status.grid(row=1, column=1, sticky="e", padx=(8, 0))
        pills = status.body
        self.pill_obs_dot = StatusDot(pills, bg=SURFACE)
        self.pill_obs_dot.pack(side="left", padx=(0, 5))
        self.pill_obs_txt = tk.Label(pills, text="OBS 检测中", bg=SURFACE, fg=MUTED_FG, font=F_SMALL)
        self.pill_obs_txt.pack(side="left", padx=(0, 9))

        self.pill_dc_dot = StatusDot(pills, bg=SURFACE)
        self.pill_dc_dot.pack(side="left", padx=(0, 5))
        self.pill_dc_txt = tk.Label(pills, text="Discord", bg=SURFACE, fg=MUTED_FG, font=F_SMALL)
        self.pill_dc_txt.pack(side="left")

        # Constrain the inspector so hardware preview remains usable in short windows.
        inspector_scroll = ScrollablePage(center, bg=BG)
        inspector_scroll.canvas.configure(height=210)
        inspector_scroll.pack(side="bottom", fill="x", padx=(22, 8), pady=(8, 10))
        inspector = MaterialSurface(inspector_scroll.inner, SURFACE, 21, padx=4, pady=4)
        inspector.pack(side="bottom", fill="x")
        self.inspector_pane = inspector.body
        self._build_inspector_pane()

        page_toolbar = self.page_toolbar = tk.Frame(center, bg=BG)
        page_toolbar.pack(fill="x", padx=22, pady=(1, 9))
        tk.Label(page_toolbar, text="页面", bg=BG, fg=DIM_FG, font=F_SMALL).pack(side="left", padx=(0, 8))
        self.page_bar = tk.Frame(page_toolbar, bg=BG)
        self.page_bar.pack(side="left", fill="x", expand=True)
        self.btn_lyrics = MaterialButton(page_toolbar, text="歌词", kind="subtle",
                                          command=lambda: self.n4_app.enqueue_command("toggle_lyrics"),
                                          padx=8, pady=4)
        self._rebuild_page_tabs()

        canvas_scroll = ScrollablePage(center, bg=BG)
        canvas_scroll.pack(fill="both", expand=True)
        canvas_scroll.bind("<Configure>", self._resize_deck)
        stage_wrap = tk.Frame(canvas_scroll.inner, bg=BG)
        stage_wrap.pack(fill="both", expand=True, padx=(22, 10), pady=(0, 4))

        deck = MaterialSurface(stage_wrap, DECK, 24, padx=12, pady=10)
        deck.pack(fill="x")

        deck_in = deck.body

        keys_grid = tk.Frame(deck_in, bg=DECK)
        keys_grid.pack(pady=(0, 8))
        self.key_frames: dict[int, RoundedSlot] = {}
        self.key_labels: dict[int, tk.Label] = {}
        for idx in range(10):
            r, c = divmod(idx, 5)
            knum = idx + 1
            holder = RoundedSlot(keys_grid, radius=13)
            holder.grid(row=r, column=c, padx=4, pady=4)
            lbl = tk.Label(holder, bg=DECK, bd=0, cursor="hand2")
            lbl.pack(padx=2, pady=2)
            self._bind_slot_events(holder.rim, "key", knum)
            self.key_frames[knum] = holder
            self.key_labels[knum] = lbl
            self._bind_slot_events(lbl, "key", knum)

        self._build_strip_preview(deck_in)

        tk.Label(
            stage_wrap,
            text="拖动槽位可交换位置，右键打开编辑菜单",
            bg=BG, fg=DIM_FG, font=F_SMALL,
        ).pack(anchor="w", pady=(5, 0))

    def _build_strip_preview(self, parent) -> None:
        strip_grid = tk.Frame(parent, bg=DECK)
        strip_grid.pack()
        self.knob_frames: dict[int, RoundedSlot] = {}
        self.strip_labels: dict[int, tk.Label] = {}
        for slot in range(1, 5):
            col = slot - 1
            strip_grid.columnconfigure(col, weight=1, uniform="strip-zone")
            holder = RoundedSlot(strip_grid, radius=9)
            holder.grid(row=0, column=col, padx=4)
            slbl = tk.Label(holder, bg=DECK, bd=0, cursor="hand2")
            slbl.pack(padx=2, pady=2)
            klbl = tk.Label(strip_grid, text=f"旋钮 {slot}", bg=DECK, fg=MUTED_FG,
                            font=F_SMALL, cursor="hand2")
            klbl.grid(row=1, column=col, pady=(5, 0))
            self.knob_frames[slot] = holder
            self.strip_labels[slot] = slbl
            self._bind_slot_events(holder.rim, "knob", slot)
            self._bind_slot_events(slbl, "knob", slot)
            self._bind_slot_events(klbl, "knob", slot)
        self._banner_preview = tk.Label(strip_grid, bg=DECK, bd=0, padx=0, pady=0,
                                        highlightthickness=0)
        self._banner_preview_key = None

    def _show_lyric_banner(self, lyrics: bytes | None, strip_w: int) -> None:
        if lyrics is None:
            if self._banner_preview_key is not None:
                self._banner_preview.grid_remove()
                self._banner_preview.configure(image="")
                self._photo_refs.pop("lyric_banner", None)
                for holder in self.knob_frames.values():
                    holder.grid()
                self._banner_preview_key = None
            return
        width = 4 * strip_w + 40
        height = round(width * 112 / 800)
        key = (lyrics, width, height)
        if key == self._banner_preview_key:
            return
        photo = self._jpeg_bytes_to_photo(lyrics, (width, height), rounded=False)
        self._photo_refs["lyric_banner"] = photo
        self._banner_preview.configure(image=photo)
        if self._banner_preview_key is None:
            for holder in self.knob_frames.values():
                holder.grid_remove()
            # Unlike place(), a spanning grid cell requests actual preview space,
            # including when lyrics arrive before any of the knob tiles.
            self._banner_preview.grid(row=0, column=0, columnspan=4)
        self._banner_preview_key = key

    def _display_pages(self) -> list[dict[str, Any]]:
        pages = self.cfg["profiles"][self._current_profile_idx()]["pages"]
        project = getattr(self.n4_app, "display_pages", None)
        return project(pages) if project else pages

    def _display_index(self, page: int | None = None) -> int:
        index = self._last_snap.get("page", 0) if page is None else page
        return max(0, min(index, len(self._display_pages()) - 1))

    def _rename_current_page(self) -> None:
        self._rename_page(self._display_index())

    def _rebuild_page_tabs(self) -> None:
        for w in self.page_bar.winfo_children():
            w.destroy()
        pages = self._display_pages()
        cur = self._last_snap.get("page", 0)
        for i, _ in enumerate(pages):
            btn = MaterialButton(
                self.page_bar, text=f"{i + 1:02d}",
                command=lambda idx=i: self.set_page(idx),
                kind="seg_on" if i == cur else "seg_off",
                padx=11, pady=4, font=F_BOLD if i == cur else F_SMALL,
            )
            btn.pack(side="left", padx=3)
            btn.bind("<Double-Button-1>", lambda _e, idx=i: self._rename_page(idx))
        MaterialButton(self.page_bar, text="＋", command=self._add_page, kind="default", padx=9, pady=4, font=F_SMALL).pack(side="left", padx=(6, 2))
        if sum(not p.get("_cuktech") for p in pages) > 1 and not pages[self._display_index()].get("_cuktech"):
            MaterialButton(self.page_bar, text="－", command=self._delete_current_page, kind="subtle", padx=9, pady=4, font=F_SMALL).pack(side="left")

    def _add_page(self) -> None:
        prof = self.cfg["profiles"][self._current_profile_idx()]
        idx = len(prof["pages"]) + 1
        new_page = {
            "name": f"第 {idx} 页",
            "keys": {str(k): empty_slot("key") for k in range(1, 11)},
            "knobs": {str(k): empty_slot("knob") for k in range(1, 5)},
        }
        prof["pages"].append(new_page)
        new_idx = next(i for i, page in enumerate(self._display_pages()) if page is new_page)
        self._persist_profiles(page_override=new_idx)
        self._rebuild_page_tabs()
        self._load_inspector_for_selection()

    def _rename_page(self, idx: int) -> None:
        page = self._display_pages()[self._display_index(idx)]
        if page.get("_cuktech"):
            return
        old = page["name"]
        name = simpledialog.askstring("重命名页面", "页面名称：", initialvalue=old, parent=self.root)
        if name and name.strip() and name.strip() != old:
            page["name"] = name.strip()
            self._persist_profiles()
            self._rebuild_page_tabs()
            self._render_snapshot(self._last_snap)

    def _delete_current_page(self) -> None:
        prof = self.cfg["profiles"][self._current_profile_idx()]
        if len(prof["pages"]) <= 1:
            return
        cur = self._display_index()
        page = self._display_pages()[cur]
        if page.get("_cuktech"):
            return
        prof["pages"].pop(next(i for i, p in enumerate(prof["pages"]) if p is page))
        new_cur = max(0, cur - 1)
        self._persist_profiles(page_override=new_cur)
        self._rebuild_page_tabs()
        self._load_inspector_for_selection()

    # ------------------------------------------------------------ 槽位拖拽、点击、右键菜单

    def _bind_slot_events(self, widget: tk.Widget, kind: str, slot_num: int) -> None:
        widget.bind("<ButtonPress-1>", lambda e, k=kind, n=slot_num: self._on_slot_press(e, k, n))
        widget.bind("<B1-Motion>", self._on_drag_motion)
        widget.bind("<ButtonRelease-1>", self._on_drag_release)
        widget.bind("<Button-3>", lambda e, k=kind, n=slot_num: self._on_slot_right_click(e, k, n))

    def _on_slot_press(self, event, kind: str, slot_num: int) -> None:
        self.select_slot(kind, slot_num)
        self._drag_data = {
            "source": "slot",
            "kind": kind,
            "slot": slot_num,
            "start_x": event.x_root,
            "start_y": event.y_root,
            "active": False,
        }

    def _on_palette_press(self, event, kind: str, action_def: dict[str, Any]) -> None:
        self._drag_data = {
            "source": "palette",
            "kind": kind,
            "action_def": action_def,
            "start_x": event.x_root,
            "start_y": event.y_root,
            "active": False,
        }

    def _on_drag_motion(self, event) -> None:
        if not self._drag_data:
            return
        dx = abs(event.x_root - self._drag_data["start_x"])
        dy = abs(event.y_root - self._drag_data["start_y"])
        if not self._drag_data["active"] and (dx > 6 or dy > 6):
            self._drag_data["active"] = True
            self._show_drag_ghost(event.x_root, event.y_root)
        if self._drag_data["active"] and self._drag_ghost is not None:
            self._drag_ghost.geometry(f"+{event.x_root + 12}+{event.y_root + 12}")

    def _show_drag_ghost(self, x: int, y: int) -> None:
        if self._drag_ghost is not None:
            self._drag_ghost.destroy()
        ghost = tk.Toplevel(self.root)
        ghost.overrideredirect(True)
        ghost.attributes("-topmost", True)
        ghost.attributes("-alpha", 0.85)
        if self._drag_data and self._drag_data["source"] == "palette":
            txt = f"绑定：{self._drag_data['action_def']['name']}"
        elif self._drag_data and self._drag_data["source"] == "preset":
            txt = f"新增页：{self._drag_data['page']['name']}"
        elif self._drag_data:
            k_name = "按键" if self._drag_data["kind"] == "key" else "旋钮"
            txt = f"移动 {k_name} {self._drag_data['slot']}"
        else:
            txt = ""
        tk.Label(
            ghost, text=txt, bg=ACCENT, fg=ACCENT_FG, font=F_BOLD, padx=10, pady=5,
        ).pack()
        ghost.geometry(f"+{x + 12}+{y + 12}")
        self._drag_ghost = ghost

    def _find_drop_target(self, x_root: int, y_root: int) -> tuple[str, int] | None:
        for k, holder in self.key_frames.items():
            hx, hy = holder.winfo_rootx(), holder.winfo_rooty()
            if hx <= x_root <= hx + holder.winfo_width() and hy <= y_root <= hy + holder.winfo_height():
                return ("key", k)
        for s, holder in self.knob_frames.items():
            hx, hy = holder.winfo_rootx(), holder.winfo_rooty()
            if hx <= x_root <= hx + holder.winfo_width() and hy <= y_root <= hy + holder.winfo_height() + 24:
                return ("knob", s)
        return None

    def _on_drag_release(self, event) -> None:
        data = self._drag_data
        self._drag_data = None
        if self._drag_ghost is not None:
            self._drag_ghost.destroy()
            self._drag_ghost = None
        if not data or not data.get("active"):
            return
        if data["source"] == "preset":
            if self._over_page_toolbar(event.x_root, event.y_root):
                self._insert_page_preset(data["page"])
            return
        if not self._can_edit_page():
            return

        target = self._find_drop_target(event.x_root, event.y_root)
        if target is None:
            return
        t_kind, t_num = target

        # 仅允许同类槽位互拖/绑定（按键 <-> 按键，旋钮 <-> 旋钮）
        if data["kind"] != t_kind:
            return

        page_data = self._editing_page_data()
        bucket = "keys" if t_kind == "key" else "knobs"

        if data["source"] == "slot":
            src_num = data["slot"]
            if src_num == t_num:
                return
            a = page_data[bucket][str(src_num)]
            b = page_data[bucket][str(t_num)]
            page_data[bucket][str(src_num)], page_data[bucket][str(t_num)] = b, a
            self.select_slot(t_kind, t_num)
            self._persist_profiles()
        elif data["source"] == "palette":
            self._assign_action_to_slot(t_kind, t_num, data["action_def"])

    def _on_slot_right_click(self, event, kind: str, slot_num: int) -> None:
        self.select_slot(kind, slot_num)
        if not self._can_edit_page():
            return
        menu = tk.Menu(self.root, tearoff=0, bg=SURFACE, fg=FG, activebackground=ACCENT, activeforeground=ACCENT_FG)
        menu.add_command(label="复制配置", command=self._copy_selected_slot)
        if self._clipboard_slot and self._clipboard_slot[0] == kind:
            menu.add_command(label="粘贴到此槽位", command=self._paste_to_selected_slot)
        menu.add_separator()
        menu.add_command(label="清空此槽位", command=self._clear_selected_slot)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _copy_selected_slot(self) -> None:
        kind, num = self.selected_slot
        slot = self._get_slot_dict(kind, num)
        self._clipboard_slot = (kind, copy.deepcopy(slot))

    def _paste_to_selected_slot(self) -> None:
        if not self._clipboard_slot or not self._can_edit_page():
            return
        c_kind, c_data = self._clipboard_slot
        kind, num = self.selected_slot
        if c_kind != kind:
            return
        bucket = "keys" if kind == "key" else "knobs"
        self._editing_page_data()[bucket][str(num)] = copy.deepcopy(c_data)
        self._persist_profiles()
        self._load_inspector_for_selection()

    def _clear_selected_slot(self) -> None:
        if not self._can_edit_page():
            return
        kind, num = self.selected_slot
        bucket = "keys" if kind == "key" else "knobs"
        self._editing_page_data()[bucket][str(num)] = empty_slot(kind)
        self._persist_profiles()
        self._load_inspector_for_selection()

    def select_slot(self, kind: str, num: int) -> None:
        self.selected_slot = (kind, num)
        # 切换右侧动作库标签自动匹配所选类型
        if self._palette_mode != kind:
            self._set_palette_mode(kind)
        self._highlight_selected_slot()
        self._load_inspector_for_selection()

    def _highlight_selected_slot(self) -> None:
        sk, sn = self.selected_slot
        for k, frame in self.key_frames.items():
            frame.set_selected(sk == "key" and sn == k)
        for s, frame in self.knob_frames.items():
            frame.set_selected(sk == "knob" and sn == s)

    # ------------------------------------------------------------ 右侧动作库（按键 / 旋钮 + 搜索）

    def _build_palette_pane(self, parent: tk.Frame) -> None:
        head = tk.Frame(parent, bg=RAIL)
        head.pack(fill="x", padx=16, pady=(21, 12))
        tk.Label(head, text="动作库", bg=RAIL, fg=FG, font=(FONT, 15, "bold"), anchor="w").pack(fill="x")
        self.palette_hint = tk.Label(head, text="拖入槽位，或双击绑定", bg=RAIL,
                                     fg=MUTED_FG, font=F_SMALL, anchor="w")
        self.palette_hint.pack(fill="x", pady=(3, 0))

        self.var_search = tk.StringVar()
        self.var_search.trace_add("write", lambda *_: self._refresh_palette_list())
        search_surface = MaterialSurface(parent, INPUT_BG, 24, padx=13, pady=5)
        search_surface.pack(fill="x", padx=14, pady=(0, 10))
        search = search_surface.body
        tk.Label(search, image=self._glyph_photo("search", 17, MUTED_FG),
                 bg=INPUT_BG, bd=0).pack(side="left", padx=(0, 6))
        sbox = tk.Entry(search, textvariable=self.var_search, bg=INPUT_BG, fg=FG, bd=0,
                        insertbackground=FG, selectbackground=ACCENT, selectforeground=ACCENT_FG,
                        font=F_BASE, width=13)
        sbox.pack(side="left", fill="x", expand=True, pady=6)
        placeholder = self.palette_search_hint = tk.Label(
            search, text="搜索动作", bg=INPUT_BG, fg=DIM_FG, font=F_BASE, bd=0)
        placeholder.place(x=23, rely=0.5, anchor="w")
        placeholder.bind("<Button-1>", lambda _e: sbox.focus_set())

        def update_search_hint(_event=None) -> None:
            if self.var_search.get() or sbox.focus_get() == sbox:
                placeholder.place_forget()
            else:
                placeholder.place(x=23, rely=0.5, anchor="w")

        sbox.bind("<FocusIn>", update_search_hint)
        sbox.bind("<FocusOut>", update_search_hint)
        self.var_search.trace_add("write", lambda *_: update_search_hint())

        seg = tk.Frame(parent, bg=RAIL)
        seg.pack(fill="x", padx=14, pady=(0, 8))
        seg.columnconfigure((0, 1, 2), weight=1)
        self.btn_pal_key = MaterialButton(seg, text="按键", command=lambda: self._set_palette_mode("key"),
                                          kind="seg_on", segment="start", pady=7, font=F_SMALL)
        self.btn_pal_key.grid(row=0, column=0, sticky="ew")
        self.btn_pal_knob = MaterialButton(seg, text="旋钮", command=lambda: self._set_palette_mode("knob"),
                                           kind="seg_off", pady=7, font=F_SMALL)
        self.btn_pal_knob.grid(row=0, column=1, sticky="ew")
        self.btn_pal_page = MaterialButton(seg, text="整页预设", command=lambda: self._set_palette_mode("page"),
                                           kind="seg_off", segment="end", pady=7, font=F_SMALL)
        self.btn_pal_page.grid(row=0, column=2, sticky="ew")

        scroll = ScrollablePage(parent, bg=RAIL)
        scroll.pack(fill="both", expand=True, padx=(8, 4), pady=(0, 10))
        self.palette_list = scroll.inner

    def _set_palette_mode(self, mode: str) -> None:
        self._palette_mode = mode
        self.btn_pal_key.set_kind("seg_on" if mode == "key" else "seg_off")
        self.btn_pal_knob.set_kind("seg_on" if mode == "knob" else "seg_off")
        self.btn_pal_page.set_kind("seg_on" if mode == "page" else "seg_off")
        self.palette_hint.configure(text="拖到页面栏，或双击新增" if mode == "page" else "拖入槽位，或双击绑定")
        self.palette_search_hint.configure(text="搜索整页预设" if mode == "page" else "搜索动作")
        self._refresh_palette_list()

    def _refresh_palette_list(self) -> None:
        self._palette_loaded = True
        for w in self.palette_list.winfo_children():
            w.destroy()
        kw = self.var_search.get().strip().lower()
        if self._palette_mode == "page":
            self._show_page_presets(kw)
            return
        items = [*coding_phrase_presets(), *KEY_ACTIONS] if self._palette_mode == "key" else KNOB_ACTIONS

        grouped: dict[str, list[dict[str, Any]]] = {}
        for act in items:
            hay = f"{act['group']} {act['name']} {act['desc']}".lower()
            if kw and kw not in hay:
                continue
            grouped.setdefault(act["group"], []).append(act)

        for grp, acts in grouped.items():
            tk.Label(self.palette_list, text=grp, bg=RAIL, fg=MUTED_FG, font=F_SMALL, anchor="w",
                     padx=8, pady=4).pack(fill="x", pady=(7, 2))
            for act in acts:
                card = tk.Frame(self.palette_list, bg=RAIL, cursor="hand2")
                card.pack(fill="x", padx=4, pady=1)
                card.columnconfigure(1, weight=1)
                icon = tk.Label(card, image=self._glyph_photo(act.get("glyph", act["id"]), 23, ACCENT),
                                bg=DECK, padx=4, pady=4, bd=0, cursor="hand2")
                icon.grid(row=0, column=0, rowspan=2, padx=(4, 8), pady=6, sticky="n")
                title = tk.Label(card, text=act["name"], bg=RAIL, fg=FG, font=F_BOLD,
                                 anchor="w", cursor="hand2")
                title.grid(row=0, column=1, sticky="ew", pady=(4, 1))
                detail = tk.Label(card, text=act["desc"], bg=RAIL, fg=MUTED_FG, font=(FONT, 8),
                                  anchor="w", wraplength=156, justify="left", cursor="hand2")
                detail.grid(row=1, column=1, sticky="ew", pady=(0, 5))

                for w in (card, icon, title, detail):
                    w.bind("<Enter>", lambda _e, row=(card, title, detail): self._style_action_row(row, SURFACE_ALT))
                    w.bind("<Leave>", lambda _e, row=(card, title, detail): self._style_action_row(row, RAIL))
                    w.bind("<Double-Button-1>", lambda _e, a=act: self._bind_palette_action_to_selected(a))
                    w.bind("<ButtonPress-1>", lambda e, m=self._palette_mode, a=act: self._on_palette_press(e, m, a))
                    w.bind("<B1-Motion>", self._on_drag_motion)
                    w.bind("<ButtonRelease-1>", self._on_drag_release)
        if not grouped:
            tk.Label(self.palette_list, text="没有匹配的动作", bg=RAIL, fg=MUTED_FG,
                     font=F_SMALL).pack(pady=14)

    def _page_presets(self):
        # Prefer this profile's original coding pages, including local custom
        # phrases/icons. The bundled defaults cover profiles without them.
        stored = self.cfg["profiles"][self._current_profile_idx()]["pages"]
        for stock, caption in zip(build_coding_pages(), ("编程 · 常用短语", "编程 · 更多短语")):
            source = next((p for p in stored if p.get("role") == stock["role"]
                           and p["name"] == stock["name"]), None)
            if source is None:
                source = next((p for p in stored if p.get("role") == stock["role"]), stock)
            yield caption, source

    def _show_page_presets(self, keyword: str) -> None:
        hint = "10 个按键＋4 个旋钮，保留短语和图标"
        for caption, source in self._page_presets():
            if keyword and keyword not in f"{caption} {source['name']} {hint}".lower():
                continue
            card = tk.Frame(self.palette_list, bg=DECK, cursor="hand2")
            card.pack(fill="x", padx=7, pady=4)
            title = tk.Label(card, text=caption, bg=DECK, fg=FG, font=F_BOLD, cursor="hand2")
            title.pack(anchor="w", padx=10, pady=(8, 1))
            detail = tk.Label(card, text=hint, bg=DECK, fg=MUTED_FG, font=F_SMALL, cursor="hand2")
            detail.pack(anchor="w", padx=10, pady=(0, 8))
            for widget in (card, title, detail):
                widget.bind("<Enter>", lambda _e, row=(card, title, detail): self._style_action_row(row, SURFACE_ALT))
                widget.bind("<Leave>", lambda _e, row=(card, title, detail): self._style_action_row(row, DECK))
                widget.bind("<ButtonPress-1>", lambda e, p=source: self._on_preset_press(e, p))
                widget.bind("<B1-Motion>", self._on_drag_motion)
                widget.bind("<ButtonRelease-1>", self._on_drag_release)
                widget.bind("<Double-Button-1>", lambda _e, p=source: self._insert_page_preset(p))
        if not self.palette_list.winfo_children():
            tk.Label(self.palette_list, text="没有匹配的预设", bg=RAIL, fg=MUTED_FG,
                     font=F_SMALL).pack(pady=14)

    def _on_preset_press(self, event, page) -> None:
        self._drag_data = {"source": "preset", "page": page, "active": False,
                           "start_x": event.x_root, "start_y": event.y_root}

    def _insert_page_preset(self, source) -> None:
        self._drag_data = None
        prof = self.cfg["profiles"][self._current_profile_idx()]
        page = copy.deepcopy(source)
        names = {p["name"] for p in prof["pages"]}
        base, i = page["name"], 2
        while page["name"] in names:
            page["name"] = f"{base} {i}"
            i += 1
        prof["pages"].append(page)
        new_idx = next(i for i, p in enumerate(self._display_pages()) if p is page)
        self._persist_profiles(page_override=new_idx)
        self._rebuild_page_tabs()
        self._refresh_palette_list()

    def _over_page_toolbar(self, x, y) -> bool:
        bar = self.page_toolbar
        left, top = bar.winfo_rootx(), bar.winfo_rooty()
        return (bar.winfo_viewable() and left <= x < left + bar.winfo_width()
                and top <= y < top + bar.winfo_height())

    @staticmethod
    def _style_action_row(widgets, background: str) -> None:
        for widget in widgets:
            widget.configure(bg=background)

    def _bind_palette_action_to_selected(self, action_def: dict[str, Any]) -> None:
        sk, sn = self.selected_slot
        if sk != self._palette_mode:
            messagebox.showinfo("提示", f"请先点选一个{'按键' if self._palette_mode == 'key' else '旋钮'}槽位，再双击绑定动作。")
            return
        self._assign_action_to_slot(sk, sn, action_def)

    def _assign_action_to_slot(self, kind: str, slot_num: int, action_def: dict[str, Any]) -> None:
        if not self._can_edit_page():
            return
        bucket = "keys" if kind == "key" else "knobs"
        self._editing_page_data()[bucket][str(slot_num)] = slot_from_action_def(kind, action_def)
        self.select_slot(kind, slot_num)
        self._persist_profiles()

    # ------------------------------------------------------------ 底部槽位属性检查器（所见即所得修改单个按键/旋钮）

    def _build_inspector_pane(self) -> None:
        inner = tk.Frame(self.inspector_pane, bg=SURFACE)
        inner.pack(fill="x")

        top = tk.Frame(inner, bg=SURFACE)
        top.pack(fill="x", padx=12, pady=(9, 0))
        self.insp_title = tk.Label(top, text="按键 1 属性", bg=SURFACE, fg=FG, font=(FONT, 12, "bold"))
        self.insp_title.pack(side="left")

        btns = tk.Frame(top, bg=SURFACE)
        btns.pack(side="right")
        MaterialButton(btns, text="清空槽位", command=self._clear_selected_slot, kind="subtle", padx=10, pady=4, font=F_SMALL).pack(side="left", padx=(0, 6))
        MaterialButton(btns, text="应用并刷新设备", command=self._apply_inspector_changes, kind="accent", padx=14, pady=4, font=F_SMALL).pack(side="left")

        form = tk.Frame(inner, bg=SURFACE)
        form.pack(fill="x")
        form.columnconfigure((1, 3), weight=1, uniform="slot_fields")

        self.var_slot_action = tk.StringVar()
        self.var_slot_label = tk.StringVar()
        self.var_slot_sub = tk.StringVar()
        self.var_slot_text_mode = tk.StringVar()
        self.var_slot_icon = tk.StringVar()
        self.var_slot_icon_act = tk.StringVar()
        self.var_slot_accent_name = tk.StringVar()

        # 行 0：动作类型 + 强调配色
        tk.Label(form, text="动作类型:", bg=SURFACE, fg=MUTED_FG, font=F_SMALL).grid(row=0, column=0, sticky="w", padx=(12, 6), pady=(10, 5))
        self.cmb_action = MaterialCombobox(form, textvariable=self.var_slot_action)
        self.cmb_action.grid(row=0, column=1, sticky="ew", padx=(0, 14), pady=(10, 5))
        self.cmb_action.combo.bind("<<ComboboxSelected>>", lambda _e: self._on_inspector_action_changed())

        tk.Label(form, text="主题配色:", bg=SURFACE, fg=MUTED_FG, font=F_SMALL).grid(row=0, column=2, sticky="w", padx=(6, 6), pady=(10, 5))
        self.cmb_accent = MaterialCombobox(
            form, textvariable=self.var_slot_accent_name, values=[p[0] for p in ACCENT_PRESETS],
        )
        self.cmb_accent.grid(row=0, column=3, sticky="ew", padx=(0, 12), pady=(10, 5))

        # 行 1：显示标题 + 副标题
        tk.Label(form, text="显示标题:", bg=SURFACE, fg=MUTED_FG, font=F_SMALL).grid(row=1, column=0, sticky="w", padx=(12, 6), pady=5)
        MaterialEntry(form, self.var_slot_label, width=1).grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=5)

        tk.Label(form, text="副标题:", bg=SURFACE, fg=MUTED_FG, font=F_SMALL).grid(row=1, column=2, sticky="w", padx=(6, 6), pady=5)
        MaterialEntry(form, self.var_slot_sub, width=1).grid(row=1, column=3, sticky="ew", padx=(0, 12), pady=5)

        # 行 2：常态图标 + 激活态图标（可浏览选图）
        tk.Label(form, text="图标文件:", bg=SURFACE, fg=MUTED_FG, font=F_SMALL).grid(row=2, column=0, sticky="w", padx=(12, 6), pady=5)
        ic_row = tk.Frame(form, bg=SURFACE)
        ic_row.grid(row=2, column=1, sticky="ew", padx=(0, 14), pady=5)
        MaterialButton(ic_row, text="选图", command=lambda: self._pick_slot_icon(self.var_slot_icon), padx=8, pady=3, font=F_SMALL).pack(side="right", padx=(4, 0))
        MaterialEntry(ic_row, self.var_slot_icon, width=1).pack(side="left", fill="x", expand=True)

        tk.Label(form, text="激活图标:", bg=SURFACE, fg=MUTED_FG, font=F_SMALL).grid(row=2, column=2, sticky="w", padx=(6, 6), pady=5)
        ic_act_row = tk.Frame(form, bg=SURFACE)
        ic_act_row.grid(row=2, column=3, sticky="ew", padx=(0, 12), pady=5)
        MaterialButton(ic_act_row, text="选图", command=lambda: self._pick_slot_icon(self.var_slot_icon_act), padx=8, pady=3, font=F_SMALL).pack(side="right", padx=(4, 0))
        MaterialEntry(ic_act_row, self.var_slot_icon_act, width=1).pack(side="left", fill="x", expand=True)

        self.text_mode_label = tk.Label(form, text="文字显示", bg=SURFACE, fg=MUTED_FG, font=F_SMALL)
        self.text_mode_label.grid(row=3, column=0, sticky="w", padx=(12, 6), pady=(2, 10))
        self.cmb_text_mode = MaterialCombobox(form, textvariable=self.var_slot_text_mode,
                                               values=list(KEY_TEXT_MODES.values()))
        self.cmb_text_mode.grid(row=3, column=1, sticky="ew", padx=(0, 14), pady=(2, 10))

        self.param_host = tk.Frame(form, bg=SURFACE)
        self.param_host.grid(row=3, column=0, columnspan=4, sticky="ew", padx=12, pady=(2, 10))
        self._param_vars: dict[str, tk.StringVar] = {}

    def _editing_page_data(self) -> dict[str, Any]:
        return self._display_pages()[self._display_index()]

    def _can_edit_page(self) -> bool:
        return not self._editing_page_data().get("_cuktech")

    def _get_slot_dict(self, kind: str, num: int) -> dict[str, Any]:
        bucket = "keys" if kind == "key" else "knobs"
        return self._editing_page_data()[bucket].get(str(num), empty_slot(kind))

    def _load_inspector_for_selection(self) -> None:
        kind, num = self.selected_slot
        slot = self._get_slot_dict(kind, num)
        kind_cn = "按键" if kind == "key" else "旋钮"
        editable = self._can_edit_page()
        self.insp_title.configure(text=f"{kind_cn} {num:02d} 属性" if editable else "充电页 · 固定布局")

        actions = KEY_ACTIONS if kind == "key" else KNOB_ACTIONS
        action_map = KEY_ACTION_MAP if kind == "key" else KNOB_ACTION_MAP
        self.cmb_action.combo.configure(values=[a["name"] for a in actions])

        act_id = slot.get("action") or "none"
        act_def = action_map.get(act_id) or actions[0]
        self.var_slot_action.set(act_def["name"])
        self.var_slot_label.set(slot.get("label") or "")
        self.var_slot_sub.set(slot.get("sub") or "")
        if kind == "key":
            self.var_slot_text_mode.set(KEY_TEXT_MODES.get(slot.get("text_mode"), KEY_TEXT_MODES["full"]))
            self.text_mode_label.grid()
            self.cmb_text_mode.grid()
            self.param_host.grid_configure(column=2, columnspan=2, padx=(6, 12))
        else:
            self.text_mode_label.grid_remove()
            self.cmb_text_mode.grid_remove()
            self.param_host.grid_configure(column=0, columnspan=4, padx=12)
        self.var_slot_icon.set(slot.get("icon") or "")
        self.var_slot_icon_act.set(slot.get("icon_active") or "")

        acc = slot.get("accent") or [70, 175, 255]
        matched_name = ACCENT_PRESETS[0][0]
        for pname, pcol in ACCENT_PRESETS:
            if list(acc) == list(pcol):
                matched_name = pname
                break
        self.var_slot_accent_name.set(matched_name)

        self._rebuild_param_fields(act_def, slot.get("params") or {})

    def _on_inspector_action_changed(self) -> None:
        kind, _ = self.selected_slot
        actions = KEY_ACTIONS if kind == "key" else KNOB_ACTIONS
        idx = self.cmb_action.current()
        act_def = actions[idx] if idx >= 0 else actions[0]
        self._rebuild_param_fields(act_def, {})

    def _rebuild_param_fields(self, act_def: dict[str, Any], params: dict[str, Any]) -> None:
        for w in self.param_host.winfo_children():
            w.destroy()
        self._param_vars.clear()
        fields = act_def.get("fields") or []
        self.param_host.columnconfigure(1, weight=1)
        for r, (fkey, flabel, ftype, fdefault) in enumerate(fields):
            tk.Label(self.param_host, text=f"{flabel}:", bg=SURFACE, fg=MUTED_FG, font=F_SMALL).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=3)
            var = tk.StringVar(value=str(params.get(fkey, fdefault)))
            self._param_vars[fkey] = var
            row_f = tk.Frame(self.param_host, bg=SURFACE)
            row_f.grid(row=r, column=1, sticky="ew", pady=3)
            MaterialEntry(row_f, var, width=1).pack(side="left", fill="x", expand=True)
            if ftype == "path":
                MaterialButton(row_f, text="浏览…", command=lambda v=var: self._pick_any_file(v), padx=10, pady=4, font=F_SMALL).pack(side="left", padx=(6, 0))

    def _pick_slot_icon(self, target_var: tk.StringVar) -> None:
        init_dir = os.path.expandvars((self.cfg.get("icons") or {}).get("dir") or "")
        picked = filedialog.askopenfilename(
            title="选择按键图标",
            initialdir=init_dir if os.path.isdir(init_dir) else None,
            filetypes=[("图片文件", "*.png;*.jpg;*.jpeg;*.webp;*.bmp"), ("所有文件", "*.*")],
        )
        if picked:
            target_var.set(picked)

    def _pick_any_file(self, target_var: tk.StringVar) -> None:
        picked = filedialog.askopenfilename(title="选择要启动的程序或文件")
        if picked:
            target_var.set(picked)

    def _apply_inspector_changes(self) -> None:
        if not self._can_edit_page():
            return
        kind, num = self.selected_slot
        actions = KEY_ACTIONS if kind == "key" else KNOB_ACTIONS
        idx = self.cmb_action.current()
        act_id = actions[idx]["id"] if idx >= 0 else "none"
        action_map = KEY_ACTION_MAP if kind == "key" else KNOB_ACTION_MAP
        act_def = action_map.get(act_id, {"fields": []})

        params: dict[str, Any] = {}
        for fkey, _lbl, ftype, fdefault in act_def.get("fields", []):
            raw_v = self._param_vars.get(fkey, tk.StringVar(value=str(fdefault))).get().strip()
            if ftype == "int":
                try:
                    params[fkey] = int(raw_v)
                except ValueError:
                    params[fkey] = int(fdefault)
            else:
                params[fkey] = raw_v

        acc_name = self.var_slot_accent_name.get()
        accent = next((col for n, col in ACCENT_PRESETS if n == acc_name), [70, 175, 255])

        slot = self._get_slot_dict(kind, num)
        slot["action"] = act_id
        slot["label"] = self.var_slot_label.get().strip()
        slot["sub"] = self.var_slot_sub.get().strip()
        if kind == "key":
            mode_index = self.cmb_text_mode.current()
            if mode_index >= 0:
                slot["text_mode"] = tuple(KEY_TEXT_MODES)[mode_index]
        slot["icon"] = self.var_slot_icon.get().strip()
        slot["icon_active"] = self.var_slot_icon_act.get().strip()
        slot["accent"] = list(accent)
        slot["params"] = params

        self._persist_profiles()

    # ------------------------------------------------------------ 第 2 页：全局设置与凭据

    def _build_settings_tab(self) -> None:
        self.var_brightness = tk.IntVar(value=75)
        self.var_step = tk.IntVar(value=5)
        self.var_icon_dir = tk.StringVar()
        self.var_custom_icons = tk.BooleanVar()
        self.var_obs_host = tk.StringVar(value="127.0.0.1")
        self.var_obs_port = tk.IntVar(value=4455)
        self.var_dc_enabled = tk.BooleanVar(value=True)
        self.var_dc_fallback = tk.BooleanVar(value=True)
        self.var_dc_cid = tk.StringVar()
        self.var_dc_secret = tk.StringVar()
        self.var_dc_mute_hk = tk.StringVar()
        self.var_dc_deaf_hk = tk.StringVar()

        tk.Frame(self.tab_settings, bg=BORDER, height=1).pack(side="bottom", fill="x")
        save_bar = tk.Frame(self.tab_settings, bg=NAV_BG)
        save_bar.pack(side="bottom", fill="x")
        save_in = tk.Frame(save_bar, bg=NAV_BG)
        save_in.pack(fill="x", padx=28, pady=12)
        self.lbl_save_hint = tk.Label(save_in, text="修改保存到本地 config.json（不随仓库提交）",
                                      bg=NAV_BG, fg=MUTED_FG, font=F_SMALL, anchor="w")
        self.lbl_save_hint.pack(side="left", fill="x", expand=True)
        MaterialButton(save_in, text="保存并立即应用", kind="accent", command=self.save_global_settings, padx=18, pady=6).pack(side="right")

        scroll = ScrollablePage(self.tab_settings, bg=BG)
        scroll.pack(fill="both", expand=True)
        body = tk.Frame(scroll.inner, bg=BG)
        body.pack(fill="x", padx=28, pady=(18, 24))

        tk.Label(body, text="全局设置", bg=BG, fg=FG, font=F_TITLE, anchor="w").pack(fill="x", pady=(0, 14))

        tk.Label(body, text="硬件与图标", bg=BG, fg=FG, font=F_SECTION, anchor="w").pack(fill="x", pady=(0, 8))
        g_hw = SettingSurface(body)
        g_hw.pack(fill="x", pady=(0, 18))

        def make_slider(parent, var: tk.IntVar, lo: int, hi: int):
            box = tk.Frame(parent, bg=SURFACE)
            box.pack()
            val_lbl = tk.Label(box, text="", bg=SURFACE, fg=FG, font=F_BOLD, width=5, anchor="e")
            val_lbl.pack(side="right", padx=(8, 0))
            var.trace_add("write", lambda *_: val_lbl.configure(text=f"{int(var.get())}%"))
            val_lbl.configure(text=f"{int(var.get())}%")
            MaterialSlider(box, var, lo, hi).pack(side="left")

        g_hw.add_row("屏幕背光亮度", "范围 5% ~ 100%", lambda p: make_slider(p, self.var_brightness, 5, 100))
        g_hw.add_row("旋钮每格步进", "控制音量、亮度、测试页单格变化幅度（1% ~ 25%）",
                     lambda p: make_slider(p, self.var_step, 1, 25))

        def dir_picker(parent):
            row = tk.Frame(parent, bg=SURFACE)
            row.pack(fill="x")
            MaterialEntry(row, self.var_icon_dir, width=30).pack(side="left", fill="x", expand=True)
            MaterialButton(row, text="浏览…", command=self._browse_icon_dir, padx=14, pady=6).pack(side="left", padx=(8, 0))

        g_hw.add_row("默认图标目录", "填写文件名（而非完整路径）时从此目录读取", dir_picker, vertical=True)

        tk.Label(body, text="Discord 本地 RPC", bg=BG, fg=FG, font=F_SECTION, anchor="w").pack(fill="x", pady=(0, 8))
        g_dc = SettingSurface(body)
        g_dc.pack(fill="x")

        def make_switch(parent, var: tk.BooleanVar):
            box = tk.Frame(parent, bg=SURFACE)
            box.pack()
            txt = tk.Label(box, text="开" if var.get() else "关", bg=SURFACE, fg=MUTED_FG, font=F_SMALL, width=3, anchor="e")
            txt.pack(side="left", padx=(0, 8))
            var.trace_add("write", lambda *_: txt.configure(text="开" if var.get() else "关"))
            Toggle(box, var, bg=SURFACE).pack(side="left")

        g_hw.add_row("使用自定义图标", "开启后其他动作也可使用已绑定的图标文件，场景背景始终显示",
                     lambda p: make_switch(p, self.var_custom_icons))
        g_dc.add_row("启用 Discord RPC", "连接本机 \\\\.\\pipe\\discord-ipc-0 以获取真实静音状态回显",
                     lambda p: make_switch(p, self.var_dc_enabled))
        g_dc.add_row("热键兜底", "未配置凭据或 Discord 未启动时，改用全局热键切换",
                     lambda p: make_switch(p, self.var_dc_fallback))
        g_dc.add_row("Client ID", "在 Discord Developer Portal 创建应用获取",
                     lambda p: MaterialEntry(p, self.var_dc_cid, width=28).pack())
        g_dc.add_row("Client Secret", "仅保存在本地 config.json，不入库不进日志",
                     lambda p: MaterialEntry(p, self.var_dc_secret, show="•", width=28).pack())
        g_dc.add_row("闭麦热键（兜底）", "如 ctrl+shift+m",
                     lambda p: MaterialEntry(p, self.var_dc_mute_hk, width=20).pack())
        g_dc.add_row("闭耳热键（兜底）", "如 ctrl+shift+d",
                     lambda p: MaterialEntry(p, self.var_dc_deaf_hk, width=20).pack())

    # ------------------------------------------------------------ 第 3 页：运行日志

    def _build_logs_tab(self) -> None:
        wrap = tk.Frame(self.tab_logs, bg=BG)
        wrap.pack(fill="both", expand=True, padx=28, pady=(18, 24))
        tk.Label(wrap, text="运行日志", bg=BG, fg=FG, font=F_TITLE, anchor="w").pack(fill="x", pady=(0, 12))
        box = SettingSurface(wrap)
        box.pack(fill="both", expand=True)
        self.txt_log = tk.Text(
            box.body, bg=INPUT_BG, fg=FG, font=("Consolas", 10), relief="flat", bd=0,
            state="disabled", wrap="word", padx=14, pady=12, insertbackground=FG,
            selectbackground=ACCENT, spacing1=2,
        )
        scroll = ttk.Scrollbar(box.body, command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scroll.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    # ------------------------------------------------------------ 配置读写与热更新

    def _load_global_settings_form(self) -> None:
        dev = self.cfg.get("device", {})
        self.var_brightness.set(int(dev.get("brightness", 75)))
        self.var_step.set(int(dev.get("step", 5)))
        self.var_icon_dir.set((self.cfg.get("icons") or {}).get("dir", ""))
        self.var_custom_icons.set(bool((self.cfg.get("icons") or {}).get("use_custom", False)))
        dc = self.cfg.get("discord", {})
        self.var_dc_enabled.set(bool(dc.get("enabled", True)))
        self.var_dc_fallback.set(bool(dc.get("hotkey_fallback", True)))
        self.var_dc_cid.set(dc.get("client_id", ""))
        self.var_dc_secret.set(dc.get("client_secret", ""))
        self.var_dc_mute_hk.set(dc.get("mute_hotkey", "ctrl+shift+m"))
        self.var_dc_deaf_hk.set(dc.get("deaf_hotkey", "ctrl+shift+d"))

    def _browse_icon_dir(self) -> None:
        picked = filedialog.askdirectory(title="选择自定义按键图标目录")
        if picked:
            self.var_icon_dir.set(picked)

    def _persist_profiles(self, page_override: int | None = None) -> None:
        write_personal_config(
            active_profile=self.cfg["active_profile"],
            profiles=self.cfg["profiles"],
            n4_player_page_v1=self.cfg.get("n4_player_page_v1", True),
            n4_coding_page_v1=self.cfg.get("n4_coding_page_v1", True),
            n4_coding_strip_v2=self.cfg.get("n4_coding_strip_v2", True),
            n4_coding_priority_v3=self.cfg.get("n4_coding_priority_v3", True),
            n4_output_pair_slot_v1=self.cfg.get("n4_output_pair_slot_v1", True),
            n4_obs_mic_slot_v1=self.cfg.get("n4_obs_mic_slot_v1", True),
            n4_retired_test_keys_v1=self.cfg.get("n4_retired_test_keys_v1", True),
        )
        self.cfg = ensure_profiles(load_config())
        self.n4_app.enqueue_command("reload_config", self.cfg)
        if page_override is not None:
            self.n4_app.enqueue_command("set_page", page_override)

    def save_global_settings(self) -> None:
        try:
            bri = max(5, min(100, int(self.var_brightness.get())))
            step = max(1, min(25, int(self.var_step.get())))
        except Exception:
            messagebox.showwarning("参数有误", "亮度和步进请填写有效数字。")
            return
        write_personal_config(
            device={"brightness": bri, "step": step},
            icons={"dir": self.var_icon_dir.get().strip(), "use_custom": self.var_custom_icons.get()},
            discord={
                "enabled": bool(self.var_dc_enabled.get()),
                "client_id": self.var_dc_cid.get().strip(),
                "client_secret": self.var_dc_secret.get().strip(),
                "hotkey_fallback": bool(self.var_dc_fallback.get()),
                "mute_hotkey": self.var_dc_mute_hk.get().strip() or "ctrl+shift+m",
                "deaf_hotkey": self.var_dc_deaf_hk.get().strip() or "ctrl+shift+d",
            },
        )
        self.cfg = ensure_profiles(load_config())
        self.n4_app.enqueue_command("reload_config", self.cfg)
        self.lbl_save_hint.configure(text="已保存到 config.json 并实时生效！", fg=GREEN)

    # ------------------------------------------------------------ 托盘与控制命令

    def show_window(self) -> None:
        self._reveal_window()
        self.root.lift()
        self.root.focus_force()

    def hide_to_tray(self) -> None:
        self.root.withdraw()

    def toggle_pause(self) -> None:
        self.n4_app.enqueue_command("resume" if self.n4_app.paused else "pause")

    def reconnect_device(self) -> None:
        self.n4_app.enqueue_command("reconnect")

    def set_page(self, page: int) -> None:
        self.n4_app.enqueue_command("set_page", page)

    def quit_app(self) -> None:
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        self.tray.stop()
        if self.worker.is_alive():
            self.worker.join(timeout=2.0)
        self.root.quit()
        self.root.destroy()

    # ------------------------------------------------------------ 缩放、队列轮询与实时渲染

    def _on_main_resize(self, event) -> None:
        w = max(320, int(event.width) - 80)
        self.alert_label.configure(wraplength=w)

    def _resize_deck(self, event) -> None:
        center_w = int(event.width) - 69
        key_px = max(49, min(96, (center_w - 60) // 5, (event.height - 98) * 4 // 11))
        strip_w = max(63, min(142, (center_w - 48) // 4, key_px * 3 // 2))
        strip_h = round(strip_w * 112 / 176)
        new_scale = (key_px, strip_h)
        if new_scale != self._preview_scale:
            self._preview_scale = new_scale
            if self._resize_pending is not None:
                self.root.after_cancel(self._resize_pending)
            self._resize_pending = self.root.after(45, self._repaint_preview)

    def _repaint_preview(self) -> None:
        self._resize_pending = None
        if self.root.winfo_viewable() and self._current_view == "editor":
            self._render_preview_images(self._last_snap)

    def _poll_ui_queue(self) -> None:
        if self.stop_event.is_set():
            return
        latest_snap: dict[str, Any] | None = None
        while True:
            try:
                kind, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "snapshot":
                latest_snap = payload
            elif kind == "log":
                self._append_log(str(payload))
            elif kind == "show":
                self.show_window()
            elif kind == "toggle_pause":
                self.toggle_pause()
            elif kind == "reconnect":
                self.reconnect_device()
            elif kind == "quit":
                self.quit_app()
                return

        if latest_snap is not None:
            prev_page = self._last_snap.get("page")
            self._last_snap = latest_snap
            self._render_snapshot(latest_snap)
            if prev_page != latest_snap.get("page"):
                self._rebuild_page_tabs()
                self._load_inspector_for_selection()
        self.root.after(100, self._poll_ui_queue)

    def _append_log(self, line: str) -> None:
        self.log_lines.append(line)
        if self._current_view == "logs":
            self._refresh_logs()

    def _refresh_logs(self) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.insert("end", "\n".join(self.log_lines) + "\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def _jpeg_bytes_to_photo(self, raw_jpeg: bytes, target_size: tuple[int, int], *, rounded=True) -> ImageTk.PhotoImage:
        im = Image.open(io.BytesIO(raw_jpeg)).rotate(180).resize(target_size, Image.LANCZOS)
        if rounded:
            width, height = target_size
            mask = _rounded_image(width, height, max(7, height // 8), "#ffffff").getchannel("A")
            im.putalpha(mask)
        return ImageTk.PhotoImage(im, master=self.root)

    def _render_snapshot(self, snap: dict[str, Any], *, draw_preview: bool = True) -> None:
        dstate = snap["device_state"]
        derr = snap["device_error"]

        state_map = {
            "connected": ("设备已接管", GREEN),
            "paused": ("已暂停", YELLOW),
            "busy": ("被 StreamDock 占用", RED),
            "not_found": ("未插设备", RED),
            "disconnected": ("未连接", MUTED_FG),
        }
        txt, col = state_map.get(dstate, (dstate, YELLOW))
        self.side_dev_dot.set(col)
        self.side_dev_lbl.configure(text=txt)
        self.btn_pause.set_text("恢复接管" if snap["paused"] else "暂停接管")
        self.tray.set_tooltip(f"MBox-N4 · {txt}")

        if derr:
            self.alert_label.configure(text=f"提示：{derr}")
            if not self.alert_frame.winfo_ismapped():
                self.alert_frame.pack(fill="x", padx=18, pady=(8, 0), before=self.tabs)
        else:
            if self.alert_frame.winfo_ismapped():
                self.alert_frame.pack_forget()

        prof = self.cfg["profiles"][self._current_profile_idx()]
        page = self._display_pages()[self._display_index(snap["page"])]
        self.lbl_top_profile.configure(text=prof["name"])
        self.lbl_top_title.configure(text=page["name"], cursor="" if page.get("_cuktech") else "hand2")
        if page.get("_cuktech"):
            self.btn_rename.pack_forget()
        elif not self.btn_rename.winfo_manager():
            self.btn_rename.pack(side="left", padx=8)
        if is_player_page(page):
            if not snap.get("lyrics_enabled", True):
                lyric_text = "歌词已关 · 点开启"
            elif snap.get("lyric_strips") is None:
                lyric_text = "等网易云桌面歌词"
            else:
                lyric_text = "歌词显示中"
            self.btn_lyrics.set_text(lyric_text)
            if not self.btn_lyrics.winfo_manager():
                self.btn_lyrics.pack(side="right")
        else:
            self.btn_lyrics.pack_forget()

        obs = snap["obs"]
        if obs.connected:
            self.pill_obs_dot.set(GREEN)
            scene = obs.current_scene or "已连接"
            self.pill_obs_txt.configure(text=f"OBS · {scene[:12]}{'…' if len(scene) > 12 else ''}", fg=FG)
        else:
            self.pill_obs_dot.set(MUTED_FG)
            self.pill_obs_txt.configure(text="OBS 离线", fg=MUTED_FG)

        dc = snap["discord"]
        if dc.connected:
            self.pill_dc_dot.set(GREEN)
            self.pill_dc_txt.configure(text=f"DC: {'闭麦' if dc.mute else '开麦'}", fg=FG)
        elif not dc.configured:
            self.pill_dc_dot.set(YELLOW)
            self.pill_dc_txt.configure(text="DC: 热键兜底", fg=MUTED_FG)
        else:
            self.pill_dc_dot.set(MUTED_FG)
            self.pill_dc_txt.configure(text="DC 未连", fg=MUTED_FG)

        if draw_preview and self.root.winfo_viewable() and self._current_view == "editor":
            self._highlight_selected_slot()
            self._render_preview_images(snap)

    def _set_preview_image(self, key, widget, raw, size, *, rounded=True):
        state = (raw, size, rounded)
        if self._preview_slots.get(key) == state:
            return
        photo = self._jpeg_bytes_to_photo(raw, size, rounded=rounded)
        self._photo_refs[key] = photo
        widget.configure(image=photo)
        self._preview_slots[key] = state

    def _render_preview_images(self, snap: dict[str, Any]) -> None:
        pages = self._display_pages()
        p_idx = self._display_index(snap["page"])
        page_data = pages[p_idx]
        frames = snap.get("virtual_page_frames") if page_data.get("_cuktech") else None
        custom_keys = frames[0] if frames else {}
        icons_dir = str((self.cfg.get("icons") or {}).get("dir") or "")

        key_px, strip_h = self._preview_scale
        strip_w = round(strip_h * 176 / 112)

        for k in range(1, 11):
            if k in custom_keys:
                self._set_preview_image(f"k{k}", self.key_labels[k], custom_keys[k], (key_px, key_px))
                continue
            slot_cfg = page_data["keys"].get(str(k)) or empty_slot("key")
            spec = build_key_tile_spec(
                slot_cfg,
                obs=snap["obs"],
                discord=snap["discord"],
                dc_fallback=bool((self.cfg.get("discord") or {}).get("hotkey_fallback", True)),
                icons_dir=icons_dir,
                use_custom_icons=bool((self.cfg.get("icons") or {}).get("use_custom", False)),
                test_knobs=snap.get("test_knobs") or {1: 50, 2: 50, 3: 50, 4: 50},
                knob_pressed=snap.get("knob_pressed") or {1: False, 2: False, 3: False, 4: False},
                knob_toggled=snap.get("knob_toggled") or {1: False, 2: False, 3: False, 4: False},
                pressed=p_idx == snap["page"] and bool((snap.get("key_pressed") or {}).get(k)),
                media=snap.get("media"),
                obs_mic_note=snap.get("obs_mic_note", ""),
            )
            raw = render_key_tile(**spec)
            self._set_preview_image(f"k{k}", self.key_labels[k], raw, (key_px, key_px))

        knobs = snap["knobs"]
        spk = snap["speaker"]
        mic = snap["mic"]
        accents = [(66, 165, 245), (102, 187, 106), (255, 167, 38), (186, 104, 200)]
        lyrics = snap.get("lyric_strips") if p_idx == snap["page"] and is_player_page(page_data) else None
        if frames:
            lyrics = frames[1]
        if isinstance(lyrics, bytes):
            self._show_lyric_banner(lyrics, strip_w)
            return
        self._show_lyric_banner(None, strip_w)
        for s in range(1, 5):
            if lyrics is not None:
                self._set_preview_image(f"s{s}", self.strip_labels[s], lyrics[s - 1],
                                        (strip_w, strip_h), rounded=False)
                continue
            kcfg = page_data["knobs"].get(str(s)) or empty_slot("knob")
            act = kcfg.get("action") or "none"
            lbl = (kcfg.get("label") or "").strip()
            acc_raw = kcfg.get("accent") or accents[s - 1]
            acc = (int(acc_raw[0]), int(acc_raw[1]), int(acc_raw[2]))
            utility = build_utility_knob_spec(
                kcfg, connected=snap["obs"].connected, levels=snap.get("obs_knob_levels") or {},
                muted_inputs=snap.get("obs_knob_mutes") or {},
                pressed=p_idx == snap["page"] and bool((snap.get("knob_pressed") or {}).get(s)),
                media=snap.get("media"),
            )
            if act in CODING_TOOLS:
                raw_s = render_coding_strip(act, acc)
            elif utility is not None:
                raw_s = render_strip_meter(**utility)
            elif act == "sys_speaker":
                raw_s = render_strip_meter(lbl or "系统音量", spk.percent, accent=acc, muted=spk.muted, glyph_name=act)
            elif act == "sys_mic":
                raw_s = render_strip_meter(lbl or "麦克风", mic.percent, accent=acc, muted=mic.muted, glyph_name=act)
            elif act == "brightness":
                raw_s = render_strip_meter(lbl or "屏幕亮度", snap["brightness"], accent=acc, glyph_name=act)
            elif act == "page_switch":
                total = max(1, len(pages))
                raw_s = render_strip_meter(lbl or "切页", 0, accent=acc, value_text=page_data["name"],
                                           glyph_name=act, page_dots=(p_idx, total))
            elif act == "knob_hotkey":
                raw_s = render_strip_meter(lbl or "旋钮热键", 50, accent=acc, value_text="热键", glyph_name=act)
            elif act == "knob_test":
                val = knobs[s]
                tog = (snap.get("knob_toggled") or {}).get(s, False)
                raw_s = render_strip_meter(lbl or f"旋钮{s}", val, accent=acc, muted=tog, glyph_name=act)
            else:
                raw_s = render_strip_meter(lbl or f"旋钮 {s}", 0, accent=(70, 78, 94), value_text="未绑定")

            self._set_preview_image(f"s{s}", self.strip_labels[s], raw_s, (strip_w, strip_h),
                                    rounded=act not in CODING_TOOLS)

    def run(self) -> int:
        self.root.mainloop()
        return 0


def main() -> int:
    cfg = load_config()
    start_min = bool(cfg.get("ui", {}).get("start_minimized", False)) or ("--minimized" in sys.argv)

    lock = SingleInstanceLock(window_title=WINDOW_TITLE)
    if not lock.acquire():
        lock.activate_existing()
        return 0

    try:
        gui = N4ControlGUI(start_minimized=start_min, start_player="--player" in sys.argv,
                           start_coding="--coding" in sys.argv)
        return gui.run()
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
