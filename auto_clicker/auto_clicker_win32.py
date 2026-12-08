"""Standalone Windows Auto-Clicker with Always-On-Top Control Panel & Draggable Target Box.

Features:
- Always-on-top dark control panel (Tkinter, DPI-aware, auto-sized)
- Visible target crosshair overlay showing the exact click location:
    * Drag the red target box directly to any spot on screen while paused
    * Automatically turns green and becomes click-through (WS_EX_TRANSPARENT) while clicking
- Adjustable speed (0.5..100 CPS presets + fine +/- control + optional ±15% jitter)
- Left or Right click, Lock Target or Follow Cursor mode
- Global Hotkeys:
    * F6 : Start / Toggle clicking
    * F7 : Stop clicking immediately
    * F8 : Quit program
"""

import ctypes
import random
import threading
import time
import tkinter as tk

import keyboard

# Win32 constants
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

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


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


_user32 = ctypes.windll.user32
_send_input = _user32.SendInput
_extra = ctypes.c_ulong(0)


def set_dpi_aware() -> None:
    """Make process Per-Monitor DPI aware so overlay coords match Win32 mouse coords 1:1."""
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


def _send_click(x: float, y: float, right_click: bool = False) -> None:
    """Send a fast low-level Win32 SendInput mouse click at physical pixel (x, y)."""
    _user32.SetCursorPos(int(round(x)), int(round(y)))
    down_flag = MOUSEEVENTF_RIGHTDOWN if right_click else MOUSEEVENTF_LEFTDOWN
    up_flag = MOUSEEVENTF_RIGHTUP if right_click else MOUSEEVENTF_LEFTUP

    events = (_INPUT * 2)(
        _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, down_flag, 0, ctypes.pointer(_extra)))),
        _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=_MOUSEINPUT(0, 0, 0, up_flag, 0, ctypes.pointer(_extra)))),
    )
    _send_input(2, ctypes.byref(events), ctypes.sizeof(_INPUT))


class _WinTargetBox:
    """Draggable floating target crosshair overlay that becomes click-through while clicking."""

    BOX_SIZE = 60

    def __init__(self, master: tk.Misc, state: dict) -> None:
        self.state = state
        self._closed = False
        self._visible = True
        self._click_through = False
        self._last_active = None
        self._drag_off_x = 0
        self._drag_off_y = 0

        sw = master.winfo_screenwidth()
        sh = master.winfo_screenheight()
        init_x = float(state.get("target_x", sw / 2.0))
        init_y = float(state.get("target_y", sh / 2.0))
        state["target_x"] = init_x
        state["target_y"] = init_y

        self.win = tk.Toplevel(master)
        self.win.overrideredirect(True)
        self.win.configure(bg=TRANSPARENT_KEY)
        self.win.wm_attributes("-topmost", True)
        self.win.wm_attributes("-transparentcolor", TRANSPARENT_KEY)

        bx = int(round(init_x - self.BOX_SIZE / 2.0))
        by = int(round(init_y - self.BOX_SIZE / 2.0))
        self.win.geometry(f"{self.BOX_SIZE}x{self.BOX_SIZE}+{bx}+{by}")

        self.canvas = tk.Canvas(
            self.win,
            width=self.BOX_SIZE,
            height=self.BOX_SIZE,
            bg=TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
            cursor="fleur",
        )
        self.canvas.pack(fill="both", expand=True)

        # Direct mouse dragging while paused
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
            print(f"[TARGET BOX] Win32 style warning: {exc}")

    def _on_drag_start(self, event: tk.Event) -> None:
        if self.state.get("active", False) or self.state.get("follow_cursor", False):
            return
        self._drag_off_x = int(event.x)
        self._drag_off_y = int(event.y)

    def _on_drag_move(self, event: tk.Event) -> None:
        if self.state.get("active", False) or self.state.get("follow_cursor", False):
            return
        new_left = int(event.x_root - self._drag_off_x)
        new_top = int(event.y_root - self._drag_off_y)
        self.win.geometry(f"{self.BOX_SIZE}x{self.BOX_SIZE}+{new_left}+{new_top}")
        self.state["target_x"] = float(new_left + self.BOX_SIZE / 2.0)
        self.state["target_y"] = float(new_top + self.BOX_SIZE / 2.0)

    def move_center(self, x: float, y: float) -> None:
        left = int(round(x - self.BOX_SIZE / 2.0))
        top = int(round(y - self.BOX_SIZE / 2.0))
        self.win.geometry(f"{self.BOX_SIZE}x{self.BOX_SIZE}+{left}+{top}")
        self.state["target_x"] = float(x)
        self.state["target_y"] = float(y)

    def _draw(self, active: bool) -> None:
        c = self.canvas
        c.delete("all")
        s = self.BOX_SIZE
        cx, cy = s / 2.0, s / 2.0
        col = "#22c55e" if active else "#ef4444"
        tint = "#14532d" if active else "#7f1d1d"

        # Subtle semi-transparent stipple fill so box is easy to grab while paused
        if not active:
            c.create_rectangle(3, 3, s - 3, s - 3, fill=tint, stipple="gray25", outline="")

        # Outer target frame
        c.create_rectangle(2, 2, s - 2, s - 2, outline=col, width=3)

        # Corner accent ticks
        t = 10
        c.create_line(2, 2, 2 + t, 2, fill="#ffffff", width=2)
        c.create_line(2, 2, 2, 2 + t, fill="#ffffff", width=2)
        c.create_line(s - 2, 2, s - 2 - t, 2, fill="#ffffff", width=2)
        c.create_line(s - 2, 2, s - 2, 2 + t, fill="#ffffff", width=2)
        c.create_line(2, s - 2, 2 + t, s - 2, fill="#ffffff", width=2)
        c.create_line(2, s - 2, 2, s - 2 - t, fill="#ffffff", width=2)
        c.create_line(s - 2, s - 2, s - 2 - t, s - 2, fill="#ffffff", width=2)
        c.create_line(s - 2, s - 2, s - 2, s - 2 - t, fill="#ffffff", width=2)

        # Crosshair lines
        c.create_line(cx - 14, cy, cx + 14, cy, fill=col, width=2)
        c.create_line(cx, cy - 14, cx, cy + 14, fill=col, width=2)

        # Exact center click pixel dot
        c.create_oval(cx - 3.5, cy - 3.5, cx + 3.5, cy + 3.5, fill="#ffffff", outline=col, width=1.5)

    def refresh(self) -> None:
        if self._closed:
            return
        try:
            show_box = bool(self.state.get("show_box", True))
            if not show_box:
                if self._visible:
                    self.win.withdraw()
                    self._visible = False
                return
            if not self._visible:
                self.win.deiconify()
                self._visible = True

            follow = bool(self.state.get("follow_cursor", False))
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


class WinAutoClickerApp:
    """Main Tkinter control panel + global hotkeys + clicker thread for Windows."""

    def __init__(self) -> None:
        set_dpi_aware()

        self.root = tk.Tk()
        self.root.title("Auto Clicker Pro")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#0f1117")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        self.state = {
            "running": True,
            "active": False,
            "cps": 10.0,
            "clicks": 0,
            "target_x": float(sw // 2),
            "target_y": float(sh // 2),
            "follow_cursor": False,
            "right_click": False,
            "jitter": False,
            "show_box": True,
        }
        self._last_active = None
        self.preset_btns: dict[int, tk.Button] = {}

        self._build_widgets()
        self.root.update_idletasks()
        win_w = max(350, self.root.winfo_reqwidth() + 10)
        win_h = max(460, self.root.winfo_reqheight() + 10)
        self.root.geometry(f"{win_w}x{win_h}+28+48")

        self.target_box = _WinTargetBox(self.root, self.state)

        # Register global hotkeys (F6 Start/Toggle, F7 Stop, F8 Quit)
        try:
            keyboard.add_hotkey("f6", self._hk_f6)
            keyboard.add_hotkey("f7", self._hk_f7)
            keyboard.add_hotkey("f8", self._hk_f8)
        except Exception as exc:
            print(f"[CLICKER] Hotkey registration warning: {exc}")

        self._click_thread = threading.Thread(target=self._click_loop, daemon=True)
        self._click_thread.start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_quit)
        self._schedule_refresh()

    def _build_widgets(self) -> None:
        bg = "#0f1117"
        card = "#1a1d27"
        card_alt = "#222634"
        border = "#2c3142"
        fg = "#f4f4f5"
        muted = "#9ca3af"

        # ── Header ──────────────────────────────────────────────
        header = tk.Frame(self.root, bg=bg)
        header.pack(fill="x", padx=16, pady=(14, 10))

        tk.Label(
            header, text="Auto Clicker", bg=bg, fg=fg, font=(FONT_FAMILY, 14, "bold")
        ).pack(side="left")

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
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=10
        )
        stat_card.pack(fill="x", padx=16, pady=(0, 10))

        s_left = tk.Frame(stat_card, bg=card)
        s_left.pack(side="left")
        tk.Label(s_left, text="จำนวนคลิก", bg=card, fg=muted, font=(FONT_FAMILY, 9)).pack(anchor="w")
        self.clicks_lbl = tk.Label(
            s_left, text="0", bg=card, fg="#4ade80", font=(FONT_FAMILY, 22, "bold")
        )
        self.clicks_lbl.pack(anchor="w")

        s_right = tk.Frame(stat_card, bg=card)
        s_right.pack(side="right")
        self.pos_lbl = tk.Label(
            s_right,
            text=f"เป้า: ({int(self.state['target_x'])}, {int(self.state['target_y'])})",
            bg=card,
            fg="#38bdf8",
            font=(FONT_FAMILY, 9, "bold"),
        )
        self.pos_lbl.pack(anchor="e", pady=(2, 4))
        self.cps_live_lbl = tk.Label(
            s_right, text="10.0 คลิก/วิ", bg=card, fg="#cbd5e1", font=(FONT_FAMILY, 10)
        )
        self.cps_live_lbl.pack(anchor="e")

        # ── Start / Stop Main Buttons (F6 / F7) ─────────────────
        btn_row = tk.Frame(self.root, bg=bg)
        btn_row.pack(fill="x", padx=16, pady=(0, 10))
        btn_row.columnconfigure(0, weight=1, uniform="mainbtn")
        btn_row.columnconfigure(1, weight=1, uniform="mainbtn")

        tk.Button(
            btn_row,
            text="▶ เริ่มคลิก [F6]",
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
            text="⏹ หยุดคลิก [F7]",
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

        # ── Speed Control Card ──────────────────────────────────
        spd_card = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=9
        )
        spd_card.pack(fill="x", padx=16, pady=(0, 10))

        spd_top = tk.Frame(spd_card, bg=card)
        spd_top.pack(fill="x", pady=(0, 6))
        tk.Label(
            spd_top, text="ความเร็วคลิก (CPS / หน่วง ms)", bg=card, fg=muted, font=(FONT_FAMILY, 9, "bold")
        ).pack(side="left")
        self.ms_lbl = tk.Label(
            spd_top, text="100 ms", bg=card, fg="#38bdf8", font=(FONT_FAMILY, 9, "bold")
        )
        self.ms_lbl.pack(side="right")

        preset_row = tk.Frame(spd_card, bg=card)
        preset_row.pack(fill="x", pady=(0, 6))
        for cps in (1, 5, 10, 20, 50):
            is_sel = abs(self.state["cps"] - cps) < 0.1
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
            pady=4,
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
            pady=4,
            cursor="hand2",
        ).pack(side="right", expand=True, fill="x", padx=(4, 0))

        # ── Target Box Options Card ─────────────────────────────
        opt_card = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=9
        )
        opt_card.pack(fill="x", padx=16, pady=(0, 10))

        tk.Label(
            opt_card,
            text="กรอบเป้าคลิก (ลากกรอบสีแดงบนจอไปวางจุดที่ต้องการ)",
            bg=card,
            fg=muted,
            font=(FONT_FAMILY, 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        row1 = tk.Frame(opt_card, bg=card)
        row1.pack(fill="x", pady=(0, 2))
        self.follow_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            row1,
            text="คลิกตามเมาส์ (ไม่ล็อกจุด)",
            variable=self.follow_var,
            command=self._on_follow_toggle,
            bg=card,
            fg=fg,
            selectcolor=card_alt,
            activebackground=card,
            activeforeground=fg,
            font=(FONT_FAMILY, 9),
        ).pack(side="left")

        self.right_var = tk.BooleanVar(value=False)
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
            font=(FONT_FAMILY, 9),
        ).pack(side="right")

        row2 = tk.Frame(opt_card, bg=card)
        row2.pack(fill="x", pady=(0, 2))
        self.jitter_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            row2,
            text="สุ่มจังหวะเล็กน้อย (±15%)",
            variable=self.jitter_var,
            command=self._on_jitter_toggle,
            bg=card,
            fg=fg,
            selectcolor=card_alt,
            activebackground=card,
            activeforeground=fg,
            font=(FONT_FAMILY, 9),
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
            font=(FONT_FAMILY, 9),
        ).pack(side="right")

        row3 = tk.Frame(opt_card, bg=card)
        row3.pack(fill="x")
        self.show_box_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            row3,
            text="แสดงกรอบเป้าบนจอ (Overlay)",
            variable=self.show_box_var,
            command=self._on_show_box_toggle,
            bg=card,
            fg="#38bdf8",
            selectcolor=card_alt,
            activebackground=card,
            activeforeground="#38bdf8",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left")

        # ── Footer ──────────────────────────────────────────────
        footer = tk.Frame(self.root, bg=bg)
        footer.pack(fill="x", padx=16, pady=(2, 12))

        tk.Label(
            footer,
            text="F6: เริ่ม/สลับ | F7: หยุด | F8: ปิด",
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

    def _update_preset_highlight(self) -> None:
        cur = float(self.state["cps"])
        for cps, btn in self.preset_btns.items():
            is_sel = abs(cur - cps) < 0.2
            btn.config(bg="#2563eb" if is_sel else "#222634", fg="#ffffff" if is_sel else "#cbd5e1")

    def _hk_f6(self) -> None:
        self.state["active"] = not self.state["active"]
        print(f"[CLICKER] F6 -> {'STARTED' if self.state['active'] else 'STOPPED'}")

    def _hk_f7(self) -> None:
        self.state["active"] = False
        print("[CLICKER] F7 -> STOPPED")

    def _hk_f8(self) -> None:
        self.state["active"] = False
        self.state["running"] = False
        print("[CLICKER] F8 -> QUIT")

    def _on_start(self) -> None:
        self.state["active"] = True
        print("[CLICKER] STARTED")

    def _on_stop(self) -> None:
        self.state["active"] = False
        print("[CLICKER] STOPPED")

    def _on_preset_cps(self, cps: int) -> None:
        self.state["cps"] = float(cps)
        self._update_preset_highlight()

    def _on_slower(self) -> None:
        cps = float(self.state["cps"])
        step = 5.0 if cps > 20 else (2.0 if cps > 5 else 0.5)
        self.state["cps"] = round(max(0.5, cps - step), 1)
        self._update_preset_highlight()

    def _on_faster(self) -> None:
        cps = float(self.state["cps"])
        step = 5.0 if cps >= 20 else (2.0 if cps >= 5 else 0.5)
        self.state["cps"] = round(min(100.0, cps + step), 1)
        self._update_preset_highlight()

    def _on_follow_toggle(self) -> None:
        self.state["follow_cursor"] = bool(self.follow_var.get())

    def _on_right_toggle(self) -> None:
        self.state["right_click"] = bool(self.right_var.get())

    def _on_jitter_toggle(self) -> None:
        self.state["jitter"] = bool(self.jitter_var.get())

    def _on_show_box_toggle(self) -> None:
        self.state["show_box"] = bool(self.show_box_var.get())
        self.target_box.refresh()

    def _on_top_toggle(self) -> None:
        self.root.attributes("-topmost", bool(self.top_var.get()))

    def _on_quit(self) -> None:
        self.state["active"] = False
        self.state["running"] = False
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        self.target_box.close()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _click_loop(self) -> None:
        while self.state["running"]:
            if not self.state["active"]:
                time.sleep(0.02)
                continue

            if self.state["follow_cursor"]:
                x, y = _get_cursor_pos()
            else:
                x, y = float(self.state["target_x"]), float(self.state["target_y"])

            _send_click(x, y, right_click=bool(self.state["right_click"]))
            self.state["clicks"] += 1

            cps = max(0.5, float(self.state["cps"]))
            delay = 1.0 / cps
            if self.state["jitter"]:
                delay *= random.uniform(0.85, 1.15)
            time.sleep(max(0.005, delay))

    def _schedule_refresh(self) -> None:
        if not self.state.get("running", True):
            self._on_quit()
            return

        self.target_box.refresh()

        active = bool(self.state.get("active", False))
        if active != self._last_active:
            self._last_active = active
            if active:
                self.status_lbl.config(text="● กำลังคลิก", bg="#14532d", fg="#4ade80")
            else:
                self.status_lbl.config(text="⏸ หยุดพัก", bg="#422006", fg="#facc15")

        cps = max(0.5, float(self.state.get("cps", 10.0)))
        interval_ms = 1000.0 / cps
        self.clicks_lbl.config(text=f"{int(self.state.get('clicks', 0)):,}")
        self.cps_live_lbl.config(text=f"{cps:.1f} คลิก/วิ")
        self.ms_lbl.config(text=f"{interval_ms:.0f} ms")
        tx = int(round(float(self.state.get("target_x", 0))))
        ty = int(round(float(self.state.get("target_y", 0))))
        self.pos_lbl.config(text=f"เป้า: ({tx}, {ty})")

        self.root.after(50, self._schedule_refresh)

    def run(self) -> None:
        self.root.mainloop()
        self.state["active"] = False
        self.state["running"] = False
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        self._click_thread.join(timeout=1.5)


if __name__ == "__main__":
    WinAutoClickerApp().run()
