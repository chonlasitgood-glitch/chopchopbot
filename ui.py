"""Modern Medium-Sized Floating UI for Roblox Auto-Chop Bot.

Runs the exact bot loop from bot.py in a background thread and displays a clean,
easy-to-read dark control panel in the top-left corner of the screen.

Usage:
    python ui.py
"""

import os
from pathlib import Path
import subprocess
import threading
import tkinter as tk
from tkinter import ttk

from bot import load_config, run_live_bot
from input_backend import IS_MACOS, IS_WINDOWS, check_macos_permissions, set_dpi_aware
if IS_WINDOWS:
    from overlay_win32 import WinGameOverlay
else:
    WinGameOverlay = None

FONT_FAMILY = "Helvetica Neue" if IS_MACOS else "Segoe UI"


class _MacButton(tk.Label):
    """Clickable Label styled as a flat button so macOS Aqua respects dark bg/fg colors."""

    def __init__(self, master, command=None, activebackground=None, activeforeground=None, **kwargs):
        self._normal_bg = kwargs.get("bg", "#222634")
        self._normal_fg = kwargs.get("fg", "#ffffff")
        self._active_bg = activebackground or self._normal_bg
        self._active_fg = activeforeground or self._normal_fg
        self._command = command
        kwargs.pop("relief", None)
        super().__init__(master, **kwargs)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def _on_click(self, _event=None):
        if self._command:
            self._command()

    def _on_enter(self, _event=None):
        super().config(bg=self._active_bg, fg=self._active_fg)

    def _on_leave(self, _event=None):
        super().config(bg=self._normal_bg, fg=self._normal_fg)

    def config(self, cnf=None, **kw):
        if "bg" in kw:
            self._normal_bg = kw["bg"]
        if "fg" in kw:
            self._normal_fg = kw["fg"]
        if "activebackground" in kw:
            self._active_bg = kw.pop("activebackground")
        if "activeforeground" in kw:
            self._active_fg = kw.pop("activeforeground")
        kw.pop("relief", None)
        return super().config(cnf, **kw)

    configure = config


def _make_button(master, **kwargs):
    if IS_MACOS:
        return _MacButton(master, **kwargs)
    return tk.Button(master, **kwargs)


class ChopBotUI:
    def __init__(self) -> None:
        set_dpi_aware()
        self.config = load_config()
        self.shared_state: dict = {
            "active": False,
            "running": True,
            "speed_offset": 0.0,
            "auto_restart": bool(self.config.get("auto_restart", {}).get("enabled", True)),
            "recording": bool(self.config.get("logging", {}).get("enabled", True)),
            "show_overlay": True,
            "self_learn": True,
            "event_sync": bool(self.config.get("detection", {}).get("event_sync", False)),
            "target_score": 0,
            "brain_stats": {},
            "status_text": "PAUSED",
            "round_chops": 0,
            "best_chops": 0,
            "total_chops": 0,
            "rounds": 0,
            "timer_pct": 0.0,
            "last_dt_ms": 0.0,
        }

        self.root = tk.Tk()
        self.root.title("Roblox Chop Bot v8.4")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#0f1117")

        self._build_widgets()
        self.root.update_idletasks()
        win_w = 350 if IS_MACOS else max(350, self.root.winfo_reqwidth() + 8)
        win_h = max(630 if IS_MACOS else 640, self.root.winfo_reqheight() + 8)
        self.root.geometry(f"{win_w}x{win_h}+24+60")
        self.overlay = (
            WinGameOverlay(self.root, self.config, self.shared_state)
            if (IS_WINDOWS and WinGameOverlay is not None)
            else None
        )

        self.bot_thread = threading.Thread(
            target=run_live_bot,
            kwargs={
                "config": self.config,
                "force_no_preview": True,
                "shared_state": self.shared_state,
            },
            daemon=True,
        )
        self.bot_thread.start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_quit)
        self._schedule_refresh()

    def _build_widgets(self) -> None:
        bg = "#0f1117"
        card = "#1a1d27"
        card_alt = "#222634"
        border = "#2c3142"
        fg = "#f4f4f5"
        muted = "#9ca3af"

        self.style = ttk.Style()
        self.style.theme_use("clam")
        self.style.configure(
            "TimerGreen.Horizontal.TProgressbar",
            troughcolor="#0f1117",
            background="#22c55e",
            bordercolor="#0f1117",
            lightcolor="#22c55e",
            darkcolor="#22c55e",
            thickness=9,
        )
        self.style.configure(
            "TimerWarn.Horizontal.TProgressbar",
            troughcolor="#0f1117",
            background="#f59e0b",
            bordercolor="#0f1117",
            lightcolor="#f59e0b",
            darkcolor="#f59e0b",
            thickness=9,
        )
        self.style.configure(
            "TimerLow.Horizontal.TProgressbar",
            troughcolor="#0f1117",
            background="#ef4444",
            bordercolor="#0f1117",
            lightcolor="#ef4444",
            darkcolor="#ef4444",
            thickness=9,
        )

        # ── Header ──────────────────────────────────────────────
        header = tk.Frame(self.root, bg=bg)
        header.pack(fill="x", padx=16, pady=(14, 10))

        title_wrap = tk.Frame(header, bg=bg)
        title_wrap.pack(side="left")
        tk.Label(
            title_wrap,
            text="Roblox Chop Bot",
            bg=bg,
            fg=fg,
            font=(FONT_FAMILY, 13, "bold"),
        ).pack(side="left")
        tk.Label(
            title_wrap,
            text="v8.4",
            bg="#1e293b",
            fg="#38bdf8",
            font=(FONT_FAMILY, 8, "bold"),
            padx=6,
            pady=1,
        ).pack(side="left", padx=(6, 0))

        self.status_lbl = tk.Label(
            header,
            text="พร้อมทำงาน",
            bg="#422006",
            fg="#facc15",
            font=(FONT_FAMILY, 9, "bold"),
            padx=10,
            pady=3,
        )
        self.status_lbl.pack(side="right")

        # ── Hero Score Cards (Round & Best) ─────────────────────
        scores = tk.Frame(self.root, bg=bg)
        scores.pack(fill="x", padx=16, pady=(0, 8))
        scores.columnconfigure(0, weight=1, uniform="score")
        scores.columnconfigure(1, weight=1, uniform="score")

        c_round = tk.Frame(
            scores, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=10
        )
        c_round.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        tk.Label(c_round, text="คะแนนรอบนี้", bg=card, fg=muted, font=(FONT_FAMILY, 9)).pack(
            anchor="w"
        )
        self.round_lbl = tk.Label(
            c_round, text="0", bg=card, fg=fg, font=(FONT_FAMILY, 24, "bold")
        )
        self.round_lbl.pack(anchor="w")

        c_best = tk.Frame(
            scores, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=10
        )
        c_best.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        tk.Label(c_best, text="สถิติสูงสุด", bg=card, fg=muted, font=(FONT_FAMILY, 9)).pack(
            anchor="w"
        )
        self.best_lbl = tk.Label(
            c_best, text="0", bg=card, fg="#4ade80", font=(FONT_FAMILY, 24, "bold")
        )
        self.best_lbl.pack(anchor="w")

        # ── Live Metrics + Timer Bar ────────────────────────────
        metrics = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=10
        )
        metrics.pack(fill="x", padx=16, pady=(0, 10))

        m_row = tk.Frame(metrics, bg=card)
        m_row.pack(fill="x")
        self.total_lbl = tk.Label(
            m_row, text="สับรวม: 0", bg=card, fg=muted, font=(FONT_FAMILY, 9)
        )
        self.total_lbl.pack(side="left")
        self.rounds_lbl = tk.Label(
            m_row, text="รอบ: 0", bg=card, fg=muted, font=(FONT_FAMILY, 9)
        )
        self.rounds_lbl.pack(side="left", padx=(14, 0))
        self.dt_lbl = tk.Label(
            m_row, text="0 ms", bg=card, fg="#38bdf8", font=(FONT_FAMILY, 9, "bold")
        )
        self.dt_lbl.pack(side="right")

        t_hdr = tk.Frame(metrics, bg=card)
        t_hdr.pack(fill="x", pady=(8, 3))
        tk.Label(t_hdr, text="หลอดเวลา", bg=card, fg=muted, font=(FONT_FAMILY, 8)).pack(
            side="left"
        )
        self.timer_lbl = tk.Label(
            t_hdr, text="0%", bg=card, fg=fg, font=(FONT_FAMILY, 8, "bold")
        )
        self.timer_lbl.pack(side="right")

        self.timer_bar = ttk.Progressbar(
            metrics,
            style="TimerGreen.Horizontal.TProgressbar",
            orient="horizontal",
            mode="determinate",
            maximum=100,
        )
        self.timer_bar.pack(fill="x")

        # ── Main Start / Pause Button ───────────────────────────
        self.toggle_btn = _make_button(
            self.root,
            text="▶  เริ่มทำงาน  [F6]",
            command=self._on_toggle,
            bg="#16a34a",
            fg="#ffffff",
            activebackground="#15803d",
            activeforeground="#ffffff",
            relief="flat",
            font=(FONT_FAMILY, 11, "bold"),
            pady=9,
            cursor="hand2",
        )
        self.toggle_btn.pack(fill="x", padx=16, pady=(0, 10))

        # ── Target Score Selector (100 / 200 / 300 / 400 / MAX) ─
        tgt_card = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=10, pady=7
        )
        tgt_card.pack(fill="x", padx=16, pady=(0, 8))
        tk.Label(
            tgt_card, text="เป้าหมายคะแนนต่อรอบ", bg=card, fg=muted, font=(FONT_FAMILY, 8, "bold")
        ).pack(anchor="w", pady=(0, 4))
        tgt_row = tk.Frame(tgt_card, bg=card)
        tgt_row.pack(fill="x")
        self.target_btns = {}
        for val, lbl in ((100, "100"), (200, "200"), (300, "300"), (400, "400"), (0, "MAX")):
            is_sel = val == 0
            b = _make_button(
                tgt_row,
                text=lbl,
                command=lambda v=val: self._on_select_target(v),
                bg="#2563eb" if is_sel else card_alt,
                fg="#ffffff" if is_sel else "#cbd5e1",
                activebackground="#1d4ed8",
                activeforeground="#ffffff",
                relief="flat",
                font=(FONT_FAMILY, 8, "bold"),
                padx=4,
                pady=3,
                cursor="hand2",
            )
            b.pack(side="left", expand=True, fill="x", padx=2)
            self.target_btns[val] = b

        # ── Speed Control Card ──────────────────────────────────
        spd_card = tk.Frame(
            self.root, bg=card, highlightbackground=border, highlightthickness=1, padx=12, pady=9
        )
        spd_card.pack(fill="x", padx=16, pady=(0, 10))

        spd_top = tk.Frame(spd_card, bg=card)
        spd_top.pack(fill="x", pady=(0, 6))
        tk.Label(
            spd_top, text="ปรับความเร็ว", bg=card, fg=muted, font=(FONT_FAMILY, 9, "bold")
        ).pack(side="left")
        tk.Label(
            spd_top, text="(คลิกตัวเลขเพื่อรีเซ็ต)", bg=card, fg="#6b7280", font=(FONT_FAMILY, 8)
        ).pack(side="right")

        spd_btns = tk.Frame(spd_card, bg=card)
        spd_btns.pack(fill="x")

        _make_button(
            spd_btns,
            text="◀ ช้าลง [F9]",
            command=self._on_slower,
            bg=card_alt,
            fg=fg,
            activebackground="#32384c",
            activeforeground=fg,
            relief="flat",
            font=(FONT_FAMILY, 9),
            padx=10,
            pady=5,
            cursor="hand2",
        ).pack(side="left", expand=True, fill="x")

        self.offset_lbl = tk.Label(
            spd_btns,
            text="+0 ms",
            bg=card,
            fg=fg,
            font=(FONT_FAMILY, 10, "bold"),
            width=8,
            cursor="hand2",
        )
        self.offset_lbl.pack(side="left", padx=4)
        self.offset_lbl.bind("<Button-1>", lambda _e: self._on_reset_speed())

        _make_button(
            spd_btns,
            text="เร็วขึ้น [F10] ▶",
            command=self._on_faster,
            bg=card_alt,
            fg=fg,
            activebackground="#32384c",
            activeforeground=fg,
            relief="flat",
            font=(FONT_FAMILY, 9),
            padx=10,
            pady=5,
            cursor="hand2",
        ).pack(side="right", expand=True, fill="x")

        # ── Options + Footer ────────────────────────────────────
        opts = tk.Frame(self.root, bg=bg)
        opts.pack(fill="x", padx=16, pady=(0, 8))

        self.auto_var = tk.BooleanVar(value=self.shared_state["auto_restart"])
        tk.Checkbutton(
            opts,
            text="เล่นใหม่อัตโนมัติ (Play Again)",
            variable=self.auto_var,
            command=self._on_auto_toggle,
            bg=bg,
            fg=fg,
            selectcolor=card,
            activebackground=bg,
            activeforeground=fg,
            font=(FONT_FAMILY, 9),
        ).pack(side="left")

        self.topmost_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opts,
            text="ลอยบนสุด",
            variable=self.topmost_var,
            command=self._on_topmost_toggle,
            bg=bg,
            fg=fg,
            selectcolor=card,
            activebackground=bg,
            activeforeground=fg,
            font=(FONT_FAMILY, 9),
        ).pack(side="right")

        ov_row = tk.Frame(self.root, bg=bg)
        ov_row.pack(fill="x", padx=16, pady=(0, 8))
        self.overlay_var = tk.BooleanVar(value=self.shared_state["show_overlay"])
        tk.Checkbutton(
            ov_row,
            text="👁 แสดง Overlay ทับหน้าเกม (คลิกทะลุได้)",
            variable=self.overlay_var,
            command=self._on_overlay_toggle,
            bg=bg,
            fg="#38bdf8",
            selectcolor=card,
            activebackground=bg,
            activeforeground="#38bdf8",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left")

        brain_card = tk.Frame(
            self.root, bg="#131826", highlightbackground="#2e3a59", highlightthickness=1, padx=10, pady=7
        )
        brain_card.pack(fill="x", padx=16, pady=(0, 8))
        b_top = tk.Frame(brain_card, bg="#131826")
        b_top.pack(fill="x")
        self.learn_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            b_top,
            text="🧠 AI",
            variable=self.learn_var,
            command=self._on_learn_toggle,
            bg="#131826",
            fg=fg,
            selectcolor=card,
            activebackground="#131826",
            activeforeground=fg,
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left")
        self.sync_var = tk.BooleanVar(value=self.shared_state["event_sync"])
        tk.Checkbutton(
            b_top,
            text="⚡ Event-Sync",
            variable=self.sync_var,
            command=self._on_event_sync_toggle,
            bg="#131826",
            fg="#38bdf8",
            selectcolor=card,
            activebackground="#131826",
            activeforeground="#38bdf8",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left", padx=(6, 0))
        _make_button(
            b_top,
            text="รีเซ็ตสมอง",
            command=self._on_reset_brain,
            bg="#27272a",
            fg="#a1a1aa",
            activebackground="#3f3f46",
            activeforeground=fg,
            relief="flat",
            font=(FONT_FAMILY, 8),
            padx=6,
            pady=2,
            cursor="hand2",
        ).pack(side="right")
        self.brain_meta_lbl = tk.Label(
            brain_card,
            text="เทรน: 0 รอบ | 76/40ms",
            bg="#131826",
            fg="#93c5fd",
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self.brain_meta_lbl.pack(fill="x", pady=(2, 0))
        self.brain_act_lbl = tk.Label(
            brain_card,
            text="พร้อมเรียนรู้ (v6)",
            bg="#131826",
            fg=muted,
            font=(FONT_FAMILY, 8),
            anchor="w",
        )
        self.brain_act_lbl.pack(fill="x")

        rec_row = tk.Frame(self.root, bg=bg)
        rec_row.pack(fill="x", padx=16, pady=(0, 8))

        self.rec_var = tk.BooleanVar(value=self.shared_state["recording"])
        tk.Checkbutton(
            rec_row,
            text="บันทึก Log & ภาพ",
            variable=self.rec_var,
            command=self._on_record_toggle,
            bg=bg,
            fg=fg,
            selectcolor=card,
            activebackground=bg,
            activeforeground=fg,
            font=(FONT_FAMILY, 9),
        ).pack(side="left")

        _make_button(
            rec_row,
            text="📂 โฟลเดอร์ Log",
            command=self._on_open_logs,
            bg="#1e293b",
            fg="#93c5fd",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            font=(FONT_FAMILY, 8, "bold"),
            padx=8,
            pady=3,
            cursor="hand2",
        ).pack(side="right")

        footer = tk.Frame(self.root, bg=bg)
        footer.pack(fill="x", padx=16, pady=(2, 12))

        tk.Label(
            footer,
            text="สลับไปจอ Roblox แล้วกด F6 เพื่อเริ่ม",
            bg=bg,
            fg="#6b7280",
            font=(FONT_FAMILY, 8),
        ).pack(side="left")

        _make_button(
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

        if IS_MACOS:
            perms = check_macos_permissions()
            missing = []
            if not perms["accessibility"]:
                missing.append("Accessibility")
            if not perms["screen_recording"]:
                missing.append("Screen Recording")
            if missing:
                tk.Label(
                    self.root,
                    text=f"⚠ โปรดอนุญาต {', '.join(missing)} ใน System Settings",
                    bg="#451a03",
                    fg="#fcd34d",
                    font=(FONT_FAMILY, 8),
                    pady=4,
                ).pack(fill="x", padx=16, pady=(0, 8))

    def _on_toggle(self) -> None:
        fn = self.shared_state.get("_toggle_fn")
        if fn:
            fn()

    def _on_slower(self) -> None:
        fn = self.shared_state.get("_slower_fn")
        if fn:
            fn()

    def _on_faster(self) -> None:
        fn = self.shared_state.get("_faster_fn")
        if fn:
            fn()

    def _on_reset_speed(self) -> None:
        self.shared_state["speed_offset"] = 0.0

    def _on_auto_toggle(self) -> None:
        self.shared_state["auto_restart"] = bool(self.auto_var.get())

    def _on_record_toggle(self) -> None:
        self.shared_state["recording"] = bool(self.rec_var.get())

    def _on_learn_toggle(self) -> None:
        self.shared_state["self_learn"] = bool(self.learn_var.get())

    def _on_event_sync_toggle(self) -> None:
        self.shared_state["event_sync"] = bool(self.sync_var.get())

    def _on_select_target(self, val: int) -> None:
        self.shared_state["target_score"] = int(val)
        for tval, b in self.target_btns.items():
            is_sel = tval == val
            b.config(bg="#2563eb" if is_sel else "#222634", fg="#ffffff" if is_sel else "#cbd5e1")

    def _on_reset_brain(self) -> None:
        fn = self.shared_state.get("_reset_brain_fn")
        if fn:
            fn()

    def _on_open_logs(self) -> None:
        target = self.shared_state.get("session_dir") or self.shared_state.get("recordings_root")
        path = Path(target) if target else Path(__file__).parent / "recordings"
        path.mkdir(parents=True, exist_ok=True)
        if IS_MACOS:
            subprocess.Popen(["open", str(path)])
        else:
            os.startfile(str(path))

    def _on_topmost_toggle(self) -> None:
        self.root.attributes("-topmost", bool(self.topmost_var.get()))

    def _on_overlay_toggle(self) -> None:
        self.shared_state["show_overlay"] = bool(self.overlay_var.get())
        if self.overlay is not None:
            self.overlay.refresh()

    def _on_quit(self) -> None:
        fn = self.shared_state.get("_stop_fn")
        if fn:
            fn()
        else:
            self.shared_state["running"] = False
        if self.overlay is not None:
            self.overlay.close()
        self.root.destroy()

    def _schedule_refresh(self) -> None:
        if not self.shared_state.get("running", True):
            try:
                self.root.destroy()
            except Exception:
                pass
            return

        st = self.shared_state
        status = st.get("status_text", "PAUSED")
        if status == "RUNNING":
            self.status_lbl.config(text="● กำลังสับ", bg="#14532d", fg="#4ade80")
        elif status == "PLAY AGAIN...":
            self.status_lbl.config(text="↻ เริ่มรอบใหม่", bg="#1e3a8a", fg="#93c5fd")
        elif status == "WAIT ROBLOX":
            self.status_lbl.config(text="รอหน้าจอ Roblox", bg="#27272a", fg="#d4d4d8")
        else:
            self.status_lbl.config(text="พร้อมทำงาน", bg="#422006", fg="#facc15")

        if st.get("active", False):
            self.toggle_btn.config(
                text="⏸  หยุดชั่วคราว  [F6]", bg="#d97706", activebackground="#b45309"
            )
        else:
            self.toggle_btn.config(
                text="▶  เริ่มทำงาน  [F6]", bg="#16a34a", activebackground="#15803d"
            )

        self.round_lbl.config(text=f"{st.get('round_chops', 0)}")
        self.best_lbl.config(text=f"{st.get('best_chops', 0)}")
        self.total_lbl.config(text=f"สับรวม: {st.get('total_chops', 0)}")
        self.rounds_lbl.config(text=f"รอบ: {st.get('rounds', 0)}")
        self.dt_lbl.config(text=f"{st.get('last_dt_ms', 0.0):.0f} ms")

        t_pct = max(0.0, min(100.0, float(st.get("timer_pct", 0.0))))
        self.timer_lbl.config(text=f"{t_pct:.0f}%")
        self.timer_bar["value"] = t_pct
        if t_pct > 50.0:
            self.timer_bar.config(style="TimerGreen.Horizontal.TProgressbar")
        elif t_pct > 25.0:
            self.timer_bar.config(style="TimerWarn.Horizontal.TProgressbar")
        else:
            self.timer_bar.config(style="TimerLow.Horizontal.TProgressbar")

        off_ms = int(round(float(st.get("speed_offset", 0.0)) * 1000))
        self.offset_lbl.config(text=f"{off_ms:+d} ms")

        bs = st.get("brain_stats") or {}
        cur_tree = str(st.get("current_tree", "พร้อมตรวจจับต้นไม้"))
        self.brain_meta_lbl.config(text=f"🌲 {cur_tree}")
        if bs:
            act = str(bs.get("last_action", "พร้อมเรียนรู้ (v8 Per-Tree)"))
            if len(act) > 48:
                act = act[:45] + "..."
            self.brain_act_lbl.config(text=f"เทรน {bs.get('rounds_trained', 0)} รอบ | {act}")

        if self.overlay is not None:
            self.overlay.refresh()

        self.root.after(60, self._schedule_refresh)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    if IS_MACOS:
        from ui_macos import ChopBotMacUI

        ChopBotMacUI().run()
    else:
        ChopBotUI().run()
