"""Auto Eat — Windows Auto-Farm & Auto-Clicker for Roblox.

Loop:
1. Walk forward (hold W) for `walk_sec` seconds to reach the farm zone
2. Jump (Spacebar) `jump_count` times with `jump_interval_sec` between jumps
3. Click the `Base` button at the draggable BASE overlay target
4. Wait `base_wait_sec` seconds to respawn at Base, then repeat!
+ Runs the full Auto-Clicker concurrently (can be toggled independently).

Hotkeys:
- F6 : Start / Toggle
- F7 : Stop immediately (safely releases W & Space)
- F8 : Quit program
"""

import ctypes
import json
from pathlib import Path
import random
import threading
import time
import tkinter as tk

import keyboard

APP_DIR = Path(__file__).parent
CONFIG_PATH = APP_DIR / "auto_eat_config.json"

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_ABSOLUTE = 0x8000
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

SM_CXSCREEN = 0
SM_CYSCREEN = 1

# Hardware scan codes (DirectInput / Roblox compatible)
SCAN_W = 0x11
SCAN_SPACE = 0x39

# Win32 window style constants
GWL_EXSTYLE = -20
GA_ROOT = 2
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

TRANSPARENT_KEY = "#010203"
FONT_FAMILY = "Segoe UI"

ULONG_PTR = ctypes.POINTER(ctypes.c_ulong)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_short),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


_user32 = ctypes.windll.user32
_send_input = _user32.SendInput
_extra = ctypes.c_ulong(0)


def set_dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


def _get_cursor_pos() -> tuple[float, float]:
    pt = _POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return float(pt.x), float(pt.y)


def _send_scancode(scan_code: int, key_up: bool) -> None:
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if key_up else 0)
    ki = _KEYBDINPUT(0, scan_code, flags, 0, ctypes.pointer(_extra))
    inp = _INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=ki))
    _send_input(1, ctypes.byref(inp), ctypes.sizeof(inp))


def _release_all_keys() -> None:
    """Ensure movement/jump keys are never left stuck down."""
    _send_scancode(SCAN_W, key_up=True)
    _send_scancode(SCAN_SPACE, key_up=True)


def _to_abs_coords(x: float, y: float) -> tuple[int, int]:
    """Convert physical screen pixels (x, y) to Win32 MOUSEEVENTF_ABSOLUTE (0..65535)."""
    sw = max(1, int(_user32.GetSystemMetrics(SM_CXSCREEN)) - 1)
    sh = max(1, int(_user32.GetSystemMetrics(SM_CYSCREEN)) - 1)
    ax = max(0, min(65535, int(round(x * 65535.0 / sw))))
    ay = max(0, min(65535, int(round(y * 65535.0 / sh))))
    return ax, ay


def _move_cursor_roblox(x: float, y: float) -> None:
    """Move both the OS cursor and Roblox's in-game cursor reliably to (x, y)."""
    ax, ay = _to_abs_coords(x, y)
    _user32.SetCursorPos(int(round(x)), int(round(y)))
    abs_move = _INPUT(
        INPUT_MOUSE,
        _INPUT_UNION(mi=_MOUSEINPUT(ax, ay, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, 0, ctypes.pointer(_extra))),
    )
    _send_input(1, ctypes.byref(abs_move), ctypes.sizeof(abs_move))
    time.sleep(0.02)
    # Relative wiggle forces Roblox's RawInput/GUI layer to update cursor position immediately
    w_r = _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(2, 0, 0, MOUSEEVENTF_MOVE, 0, ctypes.pointer(_extra))))
    w_l = _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(-2, 0, 0, MOUSEEVENTF_MOVE, 0, ctypes.pointer(_extra))))
    _send_input(1, ctypes.byref(w_r), ctypes.sizeof(w_r))
    time.sleep(0.02)
    _send_input(1, ctypes.byref(w_l), ctypes.sizeof(w_l))


def _send_fast_click(x: float, y: float, right_click: bool = False) -> None:
    """Fast low-level Win32 SendInput mouse move + click for Auto-Click."""
    ax, ay = _to_abs_coords(x, y)
    down_flag = MOUSEEVENTF_RIGHTDOWN if right_click else MOUSEEVENTF_LEFTDOWN
    up_flag = MOUSEEVENTF_RIGHTUP if right_click else MOUSEEVENTF_LEFTUP
    events = (_INPUT * 3)(
        _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(ax, ay, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, 0, ctypes.pointer(_extra)))),
        _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, down_flag, 0, ctypes.pointer(_extra)))),
        _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, up_flag, 0, ctypes.pointer(_extra)))),
    )
    _send_input(3, ctypes.byref(events), ctypes.sizeof(_INPUT))


def _click_gui_button(x: float, y: float, hold_sec: float = 0.09) -> None:
    """Move cursor to (x, y), wiggle for Roblox GUI hover, and left-click reliably."""
    _move_cursor_roblox(x, y)
    time.sleep(0.04)

    down = _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, ctypes.pointer(_extra))))
    up = _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, ctypes.pointer(_extra))))
    _send_input(1, ctypes.byref(down), ctypes.sizeof(down))
    if hold_sec > 0:
        time.sleep(hold_sec)
    _send_input(1, ctypes.byref(up), ctypes.sizeof(up))


class _DraggableTargetOverlay:
    """Draggable crosshair overlay that becomes click-through while active."""

    def __init__(
        self,
        master: tk.Misc,
        state: dict,
        x_key: str,
        y_key: str,
        label: str,
        idle_color: str,
        active_color: str,
        box_size: int = 62,
        follow_when_enabled: bool = False,
    ) -> None:
        self.state = state
        self.x_key = x_key
        self.y_key = y_key
        self.label = label
        self.idle_color = idle_color
        self.active_color = active_color
        self.box_size = box_size
        self.follow_when_enabled = follow_when_enabled

        self._closed = False
        self._visible = True
        self._click_through = False
        self._last_active = None
        self._drag_off_x = 0
        self._drag_off_y = 0

        self.win = tk.Toplevel(master)
        self.win.overrideredirect(True)
        self.win.configure(bg=TRANSPARENT_KEY)
        self.win.wm_attributes("-topmost", True)
        self.win.wm_attributes("-transparentcolor", TRANSPARENT_KEY)

        init_x = float(state[x_key])
        init_y = float(state[y_key])
        bx = int(round(init_x - self.box_size / 2.0))
        by = int(round(init_y - self.box_size / 2.0))
        self.win.geometry(f"{self.box_size}x{self.box_size}+{bx}+{by}")

        self.canvas = tk.Canvas(
            self.win,
            width=self.box_size,
            height=self.box_size,
            bg=TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
            cursor="fleur",
        )
        self.canvas.pack(fill="both", expand=True)

        self.canvas.bind("<ButtonPress-1>", self._on_drag_start)
        self.canvas.bind("<B1-Motion>", self._on_drag_move)

        self.win.update_idletasks()
        self._apply_win32_style(click_through=False)
        self._draw(active=False)

    def _get_hwnd(self) -> int:
        child = int(self.win.winfo_id())
        return int(_user32.GetAncestor(child, GA_ROOT)) or child

    def _apply_win32_style(self, click_through: bool) -> None:
        try:
            hwnd = self._get_hwnd()
            ex_style = int(_user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            base = ex_style | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
            if click_through:
                new_style = base | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
            else:
                new_style = (base & ~WS_EX_TRANSPARENT) & ~WS_EX_NOACTIVATE
            _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
            self._click_through = click_through
        except Exception as exc:
            print(f"[OVERLAY:{self.label}] Win32 style warning: {exc}")

    def _on_drag_start(self, event: tk.Event) -> None:
        if self.state.get("active", False):
            return
        if self.follow_when_enabled and self.state.get("follow_cursor", False):
            return
        self._drag_off_x = int(event.x)
        self._drag_off_y = int(event.y)

    def _on_drag_move(self, event: tk.Event) -> None:
        if self.state.get("active", False):
            return
        if self.follow_when_enabled and self.state.get("follow_cursor", False):
            return
        new_left = int(event.x_root - self._drag_off_x)
        new_top = int(event.y_root - self._drag_off_y)
        self.win.geometry(f"{self.box_size}x{self.box_size}+{new_left}+{new_top}")
        self.state[self.x_key] = float(new_left + self.box_size / 2.0)
        self.state[self.y_key] = float(new_top + self.box_size / 2.0)

    def move_center(self, x: float, y: float) -> None:
        left = int(round(x - self.box_size / 2.0))
        top = int(round(y - self.box_size / 2.0))
        self.win.geometry(f"{self.box_size}x{self.box_size}+{left}+{top}")
        self.state[self.x_key] = float(x)
        self.state[self.y_key] = float(y)

    def _draw(self, active: bool) -> None:
        c = self.canvas
        c.delete("all")
        s = self.box_size
        cx, cy = s / 2.0, s / 2.0
        col = self.active_color if active else self.idle_color

        if not active:
            c.create_rectangle(3, 3, s - 3, s - 3, fill=col, stipple="gray25", outline="")

        c.create_rectangle(2, 2, s - 2, s - 2, outline=col, width=3)

        # Corner ticks
        t = 9
        for x0, y0, x1, y1 in (
            (2, 2, 2 + t, 2),
            (2, 2, 2, 2 + t),
            (s - 2, 2, s - 2 - t, 2),
            (s - 2, 2, s - 2, 2 + t),
            (2, s - 2, 2 + t, s - 2),
            (2, s - 2, 2, s - 2 - t),
            (s - 2, s - 2, s - 2 - t, s - 2),
            (s - 2, s - 2, s - 2, s - 2 - t),
        ):
            c.create_line(x0, y0, x1, y1, fill="#ffffff", width=2)

        # Crosshair
        c.create_line(cx - 12, cy, cx + 12, cy, fill=col, width=2)
        c.create_line(cx, cy - 12, cx, cy + 12, fill=col, width=2)
        c.create_oval(cx - 3.5, cy - 3.5, cx + 3.5, cy + 3.5, fill="#ffffff", outline=col, width=1.5)

        # Compact tag label at top of box
        tid = c.create_text(
            cx,
            10,
            text=self.label,
            fill="#ffffff",
            font=(FONT_FAMILY, 7, "bold"),
            anchor="center",
        )
        bb = c.bbox(tid)
        if bb:
            rid = c.create_rectangle(bb[0] - 3, bb[1] - 1, bb[2] + 3, bb[3] + 1, fill="#0b0f19", outline="")
            c.tag_lower(rid, tid)

    def refresh(self, visible_flag: bool = True) -> None:
        if self._closed:
            return
        try:
            show_box = bool(self.state.get("show_box", True)) and visible_flag
            if not show_box:
                if self._visible:
                    self.win.withdraw()
                    self._visible = False
                return
            if not self._visible:
                self.win.deiconify()
                self._visible = True

            follow = self.follow_when_enabled and bool(self.state.get("follow_cursor", False))
            active = bool(self.state.get("active", False))

            want_click_through = active or follow
            if want_click_through != self._click_through:
                self._apply_win32_style(want_click_through)

            if follow:
                cx, cy = _get_cursor_pos()
                self.move_center(cx, cy)

            if active != self._last_active:
                self._last_active = active
                self._draw(active)
        except tk.TclError:
            self._closed = True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.win.destroy()
        except Exception:
            pass


class AutoEatApp:
    """Main Tkinter control panel + Auto-Farm loop + Auto-Clicker loop + Dual Overlays."""

    def __init__(self) -> None:
        set_dpi_aware()

        self.root = tk.Tk()
        self.root.title("Auto Eat — Auto Farm & Clicker")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#0f1117")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self._screen_cx = float(sw // 2)
        self._screen_cy = float(sh // 2)

        self.state = {
            "running": True,
            "active": False,
            # Auto-Click settings
            "auto_click": True,
            "cps": 10.0,
            "clicks": 0,
            "target_x": float(sw // 2),
            "target_y": float(sh // 2),
            "follow_cursor": False,
            "right_click": False,
            "jitter": False,
            # Auto-Farm settings
            "auto_farm": True,
            "walk_sec": 3.0,
            "jump_count": 4,
            "jump_interval_sec": 1.4,
            "base_wait_sec": 1.5,
            "base_x": float(int(round(sw * 0.500))),
            "base_y": float(int(round(sh * 0.850))),
            # Runtime telemetry
            "rounds": 0,
            "current_jump": 0,
            "phase_text": "⏸ พร้อมทำงาน",
            "phase_color": "#facc15",
            "phase_bg": "#422006",
            "clicking_base": False,
            "show_box": True,
        }
        self._load_config()

        self.preset_btns: dict[int, tk.Button] = {}
        self._build_widgets()
        self.root.update_idletasks()
        win_w = max(365, self.root.winfo_reqwidth() + 10)
        win_h = max(620, self.root.winfo_reqheight() + 10)
        self.root.geometry(f"{win_w}x{win_h}+24+36")

        # Dual draggable overlays: CLICK target (red/green) + BASE button target (orange/cyan)
        self.click_overlay = _DraggableTargetOverlay(
            self.root,
            self.state,
            x_key="target_x",
            y_key="target_y",
            label="CLICK",
            idle_color="#ef4444",
            active_color="#22c55e",
            box_size=62,
            follow_when_enabled=True,
        )
        self.base_overlay = _DraggableTargetOverlay(
            self.root,
            self.state,
            x_key="base_x",
            y_key="base_y",
            label="BASE",
            idle_color="#f97316",
            active_color="#38bdf8",
            box_size=64,
            follow_when_enabled=False,
        )

        # Register global hotkeys
        try:
            keyboard.add_hotkey("f6", self._hk_f6)
            keyboard.add_hotkey("f7", self._hk_f7)
            keyboard.add_hotkey("f8", self._hk_f8)
        except Exception as exc:
            print(f"[AUTO-EAT] Hotkey registration warning: {exc}")

        self._mouse_lock = threading.Lock()
        self._click_thread = threading.Thread(target=self._click_loop, daemon=True)
        self._farm_thread = threading.Thread(target=self._farm_loop, daemon=True)
        self._click_thread.start()
        self._farm_thread.start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_quit)
        self._schedule_refresh()

    def _load_config(self) -> None:
        if not CONFIG_PATH.exists():
            return
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            persist_keys = (
                "auto_click",
                "cps",
                "target_x",
                "target_y",
                "follow_cursor",
                "right_click",
                "jitter",
                "auto_farm",
                "walk_sec",
                "jump_count",
                "jump_interval_sec",
                "base_wait_sec",
                "base_x",
                "base_y",
                "show_box",
            )
            for k in persist_keys:
                if k in data:
                    self.state[k] = data[k]
        except Exception as exc:
            print(f"[AUTO-EAT] Config load warning: {exc}")

    def _save_config(self) -> None:
        try:
            payload = {
                "auto_click": bool(self.state["auto_click"]),
                "cps": float(self.state["cps"]),
                "target_x": round(float(self.state["target_x"]), 1),
                "target_y": round(float(self.state["target_y"]), 1),
                "follow_cursor": bool(self.state["follow_cursor"]),
                "right_click": bool(self.state["right_click"]),
                "jitter": bool(self.state["jitter"]),
                "auto_farm": bool(self.state["auto_farm"]),
                "walk_sec": round(float(self.state["walk_sec"]), 2),
                "jump_count": int(self.state["jump_count"]),
                "jump_interval_sec": round(float(self.state["jump_interval_sec"]), 2),
                "base_wait_sec": round(float(self.state["base_wait_sec"]), 2),
                "base_x": round(float(self.state["base_x"]), 1),
                "base_y": round(float(self.state["base_y"]), 1),
                "show_box": bool(self.state["show_box"]),
            }
            CONFIG_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            print(f"[AUTO-EAT] Config save warning: {exc}")

    def _make_stepper(
        self,
        parent: tk.Misc,
        label_text: str,
        val_text: str,
        on_dec,
        on_inc,
        card_bg: str,
        btn_bg: str,
        fg: str,
        muted: str,
    ) -> tk.Label:
        row = tk.Frame(parent, bg=card_bg)
        row.pack(fill="x", pady=2)
        tk.Label(row, text=label_text, bg=card_bg, fg=muted, font=(FONT_FAMILY, 9)).pack(side="left")

        ctrl = tk.Frame(row, bg=card_bg)
        ctrl.pack(side="right")
        tk.Button(
            ctrl,
            text="−",
            command=on_dec,
            bg=btn_bg,
            fg=fg,
            activebackground="#32384c",
            activeforeground=fg,
            relief="flat",
            font=(FONT_FAMILY, 9, "bold"),
            width=3,
            cursor="hand2",
        ).pack(side="left")
        lbl = tk.Label(
            ctrl,
            text=val_text,
            bg=card_bg,
            fg="#38bdf8",
            font=(FONT_FAMILY, 9, "bold"),
            width=8,
        )
        lbl.pack(side="left", padx=2)
        tk.Button(
            ctrl,
            text="+",
            command=on_inc,
            bg=btn_bg,
            fg=fg,
            activebackground="#32384c",
            activeforeground=fg,
            relief="flat",
            font=(FONT_FAMILY, 9, "bold"),
            width=3,
            cursor="hand2",
        ).pack(side="left")
        return lbl

    def _build_widgets(self) -> None:
        bg = "#0f1117"
        card = "#1a1d27"
        card_alt = "#222634"
        border = "#2c3142"
        fg = "#f4f4f5"
        muted = "#9ca3af"

        # ── Header ──────────────────────────────────────────────
        header = tk.Frame(self.root, bg=bg)
        header.pack(fill="x", padx=16, pady=(12, 8))

        title_wrap = tk.Frame(header, bg=bg)
        title_wrap.pack(side="left")
        tk.Label(
            title_wrap, text="Auto Eat", bg=bg, fg=fg, font=(FONT_FAMILY, 14, "bold")
        ).pack(side="left")
        tk.Label(
            title_wrap,
            text="FARM",
            bg="#1e293b",
            fg="#fb923c",
            font=(FONT_FAMILY, 8, "bold"),
            padx=6,
            pady=1,
        ).pack(side="left", padx=(6, 0))

        self.status_lbl = tk.Label(
            header,
            text="⏸ พร้อมทำงาน",
            bg="#422006",
            fg="#facc15",
            font=(FONT_FAMILY, 9, "bold"),
            padx=10,
            pady=3,
        )
        self.status_lbl.pack(side="right")

        # ── Live Stats Card ─────────────────────────────────────
        stat_card = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=8
        )
        stat_card.pack(fill="x", padx=16, pady=(0, 8))

        s_top = tk.Frame(stat_card, bg=card)
        s_top.pack(fill="x")

        s_col1 = tk.Frame(s_top, bg=card)
        s_col1.pack(side="left", expand=True, fill="x")
        tk.Label(s_col1, text="รอบฟาม", bg=card, fg=muted, font=(FONT_FAMILY, 8)).pack(anchor="w")
        self.rounds_lbl = tk.Label(
            s_col1, text="0", bg=card, fg="#fb923c", font=(FONT_FAMILY, 20, "bold")
        )
        self.rounds_lbl.pack(anchor="w")

        s_col2 = tk.Frame(s_top, bg=card)
        s_col2.pack(side="left", expand=True, fill="x")
        tk.Label(s_col2, text="จำนวนคลิก", bg=card, fg=muted, font=(FONT_FAMILY, 8)).pack(anchor="w")
        self.clicks_lbl = tk.Label(
            s_col2, text="0", bg=card, fg="#4ade80", font=(FONT_FAMILY, 20, "bold")
        )
        self.clicks_lbl.pack(anchor="w")

        s_col3 = tk.Frame(s_top, bg=card)
        s_col3.pack(side="right")
        self.jump_prog_lbl = tk.Label(
            s_col3, text="กระโดด: 0/4", bg=card, fg="#38bdf8", font=(FONT_FAMILY, 9, "bold")
        )
        self.jump_prog_lbl.pack(anchor="e", pady=(2, 2))
        self.cps_live_lbl = tk.Label(
            s_col3, text="10.0 คลิก/วิ", bg=card, fg="#cbd5e1", font=(FONT_FAMILY, 9)
        )
        self.cps_live_lbl.pack(anchor="e")

        self.pos_lbl = tk.Label(
            stat_card,
            text="CLICK: (960, 540)  |  BASE: (960, 918)",
            bg=card,
            fg="#64748b",
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self.pos_lbl.pack(fill="x", pady=(4, 0))

        # ── Start / Stop Main Buttons (F6 / F7) ─────────────────
        btn_row = tk.Frame(self.root, bg=bg)
        btn_row.pack(fill="x", padx=16, pady=(0, 8))
        btn_row.columnconfigure(0, weight=1, uniform="mainbtn")
        btn_row.columnconfigure(1, weight=1, uniform="mainbtn")

        tk.Button(
            btn_row,
            text="▶ เริ่มฟาม [F6]",
            command=self._on_start,
            bg="#16a34a",
            fg="#ffffff",
            activebackground="#15803d",
            activeforeground="#ffffff",
            relief="flat",
            font=(FONT_FAMILY, 10, "bold"),
            pady=8,
            cursor="hand2",
        ).grid(row=0, column=0, sticky="nsew", padx=(0, 4))

        tk.Button(
            btn_row,
            text="⏹ หยุด [F7]",
            command=self._on_stop,
            bg="#dc2626",
            fg="#ffffff",
            activebackground="#b91c1c",
            activeforeground="#ffffff",
            relief="flat",
            font=(FONT_FAMILY, 10, "bold"),
            pady=8,
            cursor="hand2",
        ).grid(row=0, column=1, sticky="nsew", padx=(4, 0))

        # ── Auto Farm Settings Card ─────────────────────────────
        farm_card = tk.Frame(
            self.root, bg=card, highlightbackground="#c2410c", highlightthickness=1, padx=12, pady=8
        )
        farm_card.pack(fill="x", padx=16, pady=(0, 8))

        self.farm_var = tk.BooleanVar(value=bool(self.state["auto_farm"]))
        tk.Checkbutton(
            farm_card,
            text="🌾 ฟามอัตโนมัติ (เดิน W → กระโดด Space → กด Base)",
            variable=self.farm_var,
            command=self._on_farm_toggle,
            bg=card,
            fg="#fb923c",
            selectcolor=card_alt,
            activebackground=card,
            activeforeground="#fb923c",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        self.walk_lbl = self._make_stepper(
            farm_card,
            "เวลาเดินไปจุดฟาม (กด W):",
            f"{self.state['walk_sec']:.1f} วิ",
            lambda: self._adjust_walk(-0.5),
            lambda: self._adjust_walk(+0.5),
            card,
            card_alt,
            fg,
            muted,
        )
        self.jumps_lbl = self._make_stepper(
            farm_card,
            "จำนวนกระโดด (Space):",
            f"{int(self.state['jump_count'])} ครั้ง",
            lambda: self._adjust_jumps(-1),
            lambda: self._adjust_jumps(+1),
            card,
            card_alt,
            fg,
            muted,
        )
        self.jint_lbl = self._make_stepper(
            farm_card,
            "เว้นจังหวะต่อการกระโดด:",
            f"{self.state['jump_interval_sec']:.1f} วิ",
            lambda: self._adjust_jump_int(-0.2),
            lambda: self._adjust_jump_int(+0.2),
            card,
            card_alt,
            fg,
            muted,
        )
        self.bwait_lbl = self._make_stepper(
            farm_card,
            "รอหลังกดปุ่ม Base:",
            f"{self.state['base_wait_sec']:.1f} วิ",
            lambda: self._adjust_base_wait(-0.3),
            lambda: self._adjust_base_wait(+0.3),
            card,
            card_alt,
            fg,
            muted,
        )

        # ── Auto Click Card ─────────────────────────────────────
        spd_card = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=8
        )
        spd_card.pack(fill="x", padx=16, pady=(0, 8))

        spd_top = tk.Frame(spd_card, bg=card)
        spd_top.pack(fill="x", pady=(0, 5))
        self.click_var = tk.BooleanVar(value=bool(self.state["auto_click"]))
        tk.Checkbutton(
            spd_top,
            text="🖱 Auto Click (กินอัตโนมัติ)",
            variable=self.click_var,
            command=self._on_click_toggle,
            bg=card,
            fg="#4ade80",
            selectcolor=card_alt,
            activebackground=card,
            activeforeground="#4ade80",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left")
        self.ms_lbl = tk.Label(
            spd_top, text="100 ms", bg=card, fg="#38bdf8", font=(FONT_FAMILY, 9, "bold")
        )
        self.ms_lbl.pack(side="right")

        preset_row = tk.Frame(spd_card, bg=card)
        preset_row.pack(fill="x", pady=(0, 5))
        for cps in (1, 5, 10, 20, 50):
            is_sel = abs(float(self.state["cps"]) - cps) < 0.1
            b = tk.Button(
                preset_row,
                text=f"{cps}/วิ",
                command=lambda v=cps: self._on_preset_cps(v),
                bg="#2563eb" if is_sel else card_alt,
                fg="#ffffff" if is_sel else "#cbd5e1",
                activebackground="#1d4ed8",
                activeforeground="#ffffff",
                relief="flat",
                font=(FONT_FAMILY, 8, "bold"),
                pady=3,
                cursor="hand2",
            )
            b.pack(side="left", expand=True, fill="x", padx=2)
            self.preset_btns[cps] = b

        fine_row = tk.Frame(spd_card, bg=card)
        fine_row.pack(fill="x")
        tk.Button(
            fine_row,
            text="◀ ช้าลง",
            command=self._on_slower,
            bg=card_alt,
            fg=fg,
            activebackground="#32384c",
            activeforeground=fg,
            relief="flat",
            font=(FONT_FAMILY, 9),
            pady=3,
            cursor="hand2",
        ).pack(side="left", expand=True, fill="x", padx=(0, 4))
        tk.Button(
            fine_row,
            text="เร็วขึ้น ▶",
            command=self._on_faster,
            bg=card_alt,
            fg=fg,
            activebackground="#32384c",
            activeforeground=fg,
            relief="flat",
            font=(FONT_FAMILY, 9),
            pady=3,
            cursor="hand2",
        ).pack(side="right", expand=True, fill="x", padx=(4, 0))

        # ── Overlay & Misc Options Card ─────────────────────────
        opt_card = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=7
        )
        opt_card.pack(fill="x", padx=16, pady=(0, 8))

        tk.Label(
            opt_card,
            text="ลากกรอบสีแดง (CLICK) และกรอบสีส้ม (BASE) ไปวางจุดที่ต้องการตอนหยุดพัก",
            bg=card,
            fg=muted,
            font=(FONT_FAMILY, 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        row1 = tk.Frame(opt_card, bg=card)
        row1.pack(fill="x")
        self.follow_var = tk.BooleanVar(value=bool(self.state["follow_cursor"]))
        tk.Checkbutton(
            row1,
            text="คลิกตามเมาส์",
            variable=self.follow_var,
            command=self._on_follow_toggle,
            bg=card,
            fg=fg,
            selectcolor=card_alt,
            activebackground=card,
            activeforeground=fg,
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        self.right_var = tk.BooleanVar(value=bool(self.state["right_click"]))
        tk.Checkbutton(
            row1,
            text="คลิกขวา",
            variable=self.right_var,
            command=self._on_right_toggle,
            bg=card,
            fg=fg,
            selectcolor=card_alt,
            activebackground=card,
            activeforeground=fg,
            font=(FONT_FAMILY, 8),
        ).pack(side="left", padx=(8, 0))

        self.jitter_var = tk.BooleanVar(value=bool(self.state["jitter"]))
        tk.Checkbutton(
            row1,
            text="สุ่มจังหวะ ±15%",
            variable=self.jitter_var,
            command=self._on_jitter_toggle,
            bg=card,
            fg=fg,
            selectcolor=card_alt,
            activebackground=card,
            activeforeground=fg,
            font=(FONT_FAMILY, 8),
        ).pack(side="right")

        row2 = tk.Frame(opt_card, bg=card)
        row2.pack(fill="x", pady=(2, 0))
        self.show_box_var = tk.BooleanVar(value=bool(self.state["show_box"]))
        tk.Checkbutton(
            row2,
            text="👁 แสดงกรอบเป้าบนจอ (CLICK + BASE)",
            variable=self.show_box_var,
            command=self._on_show_box_toggle,
            bg=card,
            fg="#38bdf8",
            selectcolor=card_alt,
            activebackground=card,
            activeforeground="#38bdf8",
            font=(FONT_FAMILY, 8, "bold"),
        ).pack(side="left")

        self.top_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            row2,
            text="ลอยบนสุด",
            variable=self.top_var,
            command=self._on_top_toggle,
            bg=card,
            fg=fg,
            selectcolor=card_alt,
            activebackground=card,
            activeforeground=fg,
            font=(FONT_FAMILY, 8),
        ).pack(side="right")

        # ── Footer ──────────────────────────────────────────────
        footer = tk.Frame(self.root, bg=bg)
        footer.pack(fill="x", padx=16, pady=(2, 10))

        tk.Label(
            footer,
            text="สลับไปจอ Roblox แล้วกด F6 เริ่ม | F7 หยุด | F8 ปิด",
            bg=bg,
            fg="#6b7280",
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        tk.Button(
            footer,
            text="ปิด [F8]",
            command=self._on_quit,
            bg="#7f1d1d",
            fg="#fecaca",
            activebackground="#991b1b",
            activeforeground="#ffffff",
            relief="flat",
            font=(FONT_FAMILY, 9, "bold"),
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

    # ── Callbacks ───────────────────────────────────────────────
    def _set_phase(self, text: str, color: str, bg: str) -> None:
        self.state["phase_text"] = text
        self.state["phase_color"] = color
        self.state["phase_bg"] = bg

    def _update_preset_highlight(self) -> None:
        cur = float(self.state["cps"])
        for cps, btn in self.preset_btns.items():
            is_sel = abs(cur - cps) < 0.2
            btn.config(bg="#2563eb" if is_sel else "#222634", fg="#ffffff" if is_sel else "#cbd5e1")

    def _hk_f6(self) -> None:
        self.state["active"] = not self.state["active"]
        if not self.state["active"]:
            _release_all_keys()
            self._set_phase("⏸ หยุดพัก", "#facc15", "#422006")
        print(f"[AUTO-EAT] F6 -> {'STARTED' if self.state['active'] else 'STOPPED'}")

    def _hk_f7(self) -> None:
        self.state["active"] = False
        _release_all_keys()
        self._set_phase("⏸ หยุดพัก", "#facc15", "#422006")
        print("[AUTO-EAT] F7 -> STOPPED")

    def _hk_f8(self) -> None:
        self.state["active"] = False
        self.state["running"] = False
        _release_all_keys()
        print("[AUTO-EAT] F8 -> QUIT")

    def _on_start(self) -> None:
        self.state["active"] = True
        print("[AUTO-EAT] STARTED")

    def _on_stop(self) -> None:
        self.state["active"] = False
        _release_all_keys()
        self._set_phase("⏸ หยุดพัก", "#facc15", "#422006")
        print("[AUTO-EAT] STOPPED")

    def _on_farm_toggle(self) -> None:
        self.state["auto_farm"] = bool(self.farm_var.get())
        self._save_config()

    def _on_click_toggle(self) -> None:
        self.state["auto_click"] = bool(self.click_var.get())
        self._save_config()

    def _adjust_walk(self, delta: float) -> None:
        self.state["walk_sec"] = round(max(0.5, min(15.0, float(self.state["walk_sec"]) + delta)), 1)
        self.walk_lbl.config(text=f"{self.state['walk_sec']:.1f} วิ")
        self._save_config()

    def _adjust_jumps(self, delta: int) -> None:
        self.state["jump_count"] = max(1, min(50, int(self.state["jump_count"]) + delta))
        self.jumps_lbl.config(text=f"{int(self.state['jump_count'])} ครั้ง")
        self._save_config()

    def _adjust_jump_int(self, delta: float) -> None:
        self.state["jump_interval_sec"] = round(
            max(0.3, min(5.0, float(self.state["jump_interval_sec"]) + delta)), 1
        )
        self.jint_lbl.config(text=f"{self.state['jump_interval_sec']:.1f} วิ")
        self._save_config()

    def _adjust_base_wait(self, delta: float) -> None:
        self.state["base_wait_sec"] = round(
            max(0.5, min(6.0, float(self.state["base_wait_sec"]) + delta)), 1
        )
        self.bwait_lbl.config(text=f"{self.state['base_wait_sec']:.1f} วิ")
        self._save_config()

    def _on_preset_cps(self, cps: int) -> None:
        self.state["cps"] = float(cps)
        self._update_preset_highlight()
        self._save_config()

    def _on_slower(self) -> None:
        cps = float(self.state["cps"])
        step = 5.0 if cps > 20 else (2.0 if cps > 5 else 0.5)
        self.state["cps"] = round(max(0.5, cps - step), 1)
        self._update_preset_highlight()
        self._save_config()

    def _on_faster(self) -> None:
        cps = float(self.state["cps"])
        step = 5.0 if cps >= 20 else (2.0 if cps >= 5 else 0.5)
        self.state["cps"] = round(min(100.0, cps + step), 1)
        self._update_preset_highlight()
        self._save_config()

    def _on_follow_toggle(self) -> None:
        self.state["follow_cursor"] = bool(self.follow_var.get())
        self._save_config()

    def _on_right_toggle(self) -> None:
        self.state["right_click"] = bool(self.right_var.get())
        self._save_config()

    def _on_jitter_toggle(self) -> None:
        self.state["jitter"] = bool(self.jitter_var.get())
        self._save_config()

    def _on_show_box_toggle(self) -> None:
        self.state["show_box"] = bool(self.show_box_var.get())
        self.click_overlay.refresh(visible_flag=bool(self.state["auto_click"]))
        self.base_overlay.refresh(visible_flag=bool(self.state["auto_farm"]))
        self._save_config()

    def _on_top_toggle(self) -> None:
        self.root.attributes("-topmost", bool(self.top_var.get()))

    def _on_quit(self) -> None:
        self.state["active"] = False
        self.state["running"] = False
        _release_all_keys()
        self._save_config()
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        self.click_overlay.close()
        self.base_overlay.close()
        try:
            self.root.destroy()
        except Exception:
            pass

    # ── Worker Threads ──────────────────────────────────────────
    def _sleep_interruptible(self, duration: float) -> bool:
        """Sleep up to `duration` seconds; return False immediately if stopped."""
        end = time.perf_counter() + max(0.0, duration)
        while self.state["running"] and self.state["active"]:
            rem = end - time.perf_counter()
            if rem <= 0:
                return True
            time.sleep(min(0.04, rem))
        return False

    def _click_loop(self) -> None:
        while self.state["running"]:
            if (
                not self.state["active"]
                or not self.state["auto_click"]
                or self.state["clicking_base"]
            ):
                time.sleep(0.02)
                continue

            with self._mouse_lock:
                if (
                    not self.state["active"]
                    or not self.state["auto_click"]
                    or self.state["clicking_base"]
                ):
                    continue
                if self.state["follow_cursor"]:
                    x, y = _get_cursor_pos()
                else:
                    x, y = float(self.state["target_x"]), float(self.state["target_y"])
                _send_fast_click(x, y, right_click=bool(self.state["right_click"]))
                self.state["clicks"] += 1

            cps = max(0.5, float(self.state["cps"]))
            delay = 1.0 / cps
            if self.state["jitter"]:
                delay *= random.uniform(0.85, 1.15)
            time.sleep(max(0.005, delay))

    def _farm_loop(self) -> None:
        while self.state["running"]:
            if not self.state["active"]:
                self.state["current_jump"] = 0
                time.sleep(0.04)
                continue

            if not self.state["auto_farm"]:
                self._set_phase("● กำลังคลิก", "#4ade80", "#14532d")
                time.sleep(0.05)
                continue

            # ── Step 1: Walk forward to farm zone (hold W) ──────
            walk_sec = float(self.state["walk_sec"])
            self._set_phase(f"🚶 เดินไปฟาม ({walk_sec:.1f}s)", "#38bdf8", "#0c4a6e")
            _send_scancode(SCAN_W, key_up=False)
            ok = self._sleep_interruptible(walk_sec)
            _send_scancode(SCAN_W, key_up=True)
            if not ok:
                continue

            # Short settle after arriving at farm zone
            if not self._sleep_interruptible(0.25):
                continue

            # ── Step 2: Jump N times with Spacebar ──────────────
            total_jumps = int(self.state["jump_count"])
            jump_int = float(self.state["jump_interval_sec"])
            aborted = False
            for j in range(1, total_jumps + 1):
                if not self.state["running"] or not self.state["active"]:
                    aborted = True
                    break
                self.state["current_jump"] = j
                self._set_phase(f"🦘 กระโดด {j}/{total_jumps}", "#4ade80", "#14532d")
                _send_scancode(SCAN_SPACE, key_up=False)
                if not self._sleep_interruptible(0.10):
                    _send_scancode(SCAN_SPACE, key_up=True)
                    aborted = True
                    break
                _send_scancode(SCAN_SPACE, key_up=True)

                wait_after = jump_int if j < total_jumps else min(0.8, jump_int)
                if not self._sleep_interruptible(wait_after):
                    aborted = True
                    break
            if aborted:
                _release_all_keys()
                continue

            # ── Step 3: Pause Auto-Click -> Wait -> Click BASE -> Wait -> Resume ─
            self.state["clicking_base"] = True
            clicked_ok = False
            try:
                # 1) Pause Auto-Click and wait 0.35s before clicking BASE
                self._set_phase("⏳ เว้นรอกด BASE...", "#fb923c", "#431407")
                if not self._sleep_interruptible(0.35):
                    continue

                # 2) Exclusively lock mouse, click BASE, then return cursor to screen center
                self._set_phase("🏠 กดปุ่ม BASE", "#fb923c", "#431407")
                with self._mouse_lock:
                    if self.state["running"] and self.state["active"]:
                        bx = float(self.state["base_x"])
                        by = float(self.state["base_y"])
                        _click_gui_button(bx, by, hold_sec=0.09)
                        time.sleep(0.06)
                        # Move cursor back to screen center (or CLICK target) with SendInput so Roblox updates it!
                        if self.state["follow_cursor"]:
                            rx, ry = self._screen_cx, self._screen_cy
                        else:
                            rx, ry = float(self.state["target_x"]), float(self.state["target_y"])
                        _move_cursor_roblox(rx, ry)
                        clicked_ok = True

                # 3) Wait 0.35s after clicking BASE before resuming Auto-Click
                if clicked_ok:
                    self._sleep_interruptible(0.35)
            finally:
                self.state["clicking_base"] = False

            if not clicked_ok or not self.state["running"] or not self.state["active"]:
                continue

            # ── Step 4: Wait to respawn at Base, then repeat ────
            self.state["rounds"] = int(self.state["rounds"]) + 1
            self.state["current_jump"] = 0
            base_wait = float(self.state["base_wait_sec"])
            self._set_phase(f"↻ รอกลับ Base ({base_wait:.1f}s)", "#c084fc", "#3b0764")
            if not self._sleep_interruptible(base_wait):
                continue

    # ── UI Refresh Loop ─────────────────────────────────────────
    def _schedule_refresh(self) -> None:
        if not self.state.get("running", True):
            self._on_quit()
            return

        self.click_overlay.refresh(visible_flag=bool(self.state["auto_click"]))
        self.base_overlay.refresh(visible_flag=bool(self.state["auto_farm"]))

        self.status_lbl.config(
            text=str(self.state["phase_text"]),
            fg=str(self.state["phase_color"]),
            bg=str(self.state["phase_bg"]),
        )

        cps = max(0.5, float(self.state["cps"]))
        interval_ms = 1000.0 / cps
        self.rounds_lbl.config(text=f"{int(self.state['rounds']):,}")
        self.clicks_lbl.config(text=f"{int(self.state['clicks']):,}")
        self.jump_prog_lbl.config(
            text=f"กระโดด: {int(self.state['current_jump'])}/{int(self.state['jump_count'])}"
        )
        self.cps_live_lbl.config(text=f"{cps:.1f} คลิก/วิ")
        self.ms_lbl.config(text=f"{interval_ms:.0f} ms")

        tx, ty = int(round(float(self.state["target_x"]))), int(round(float(self.state["target_y"])))
        bx, by = int(round(float(self.state["base_x"]))), int(round(float(self.state["base_y"])))
        self.pos_lbl.config(text=f"CLICK: ({tx}, {ty})  |  BASE: ({bx}, {by})")

        self.root.after(50, self._schedule_refresh)

    def run(self) -> None:
        self.root.mainloop()
        self.state["active"] = False
        self.state["running"] = False
        _release_all_keys()
        self._save_config()
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        self._click_thread.join(timeout=1.5)
        self._farm_thread.join(timeout=1.5)


if __name__ == "__main__":
    AutoEatApp().run()
