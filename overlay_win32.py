"""Transparent, Click-Through, Capture-Invisible Live Overlay for Windows (v8.4).

Draws directly on top of the Roblox window showing:
- Live ROI boxes (S6, S5, S4 pairs, trunk_seg6, timer_bar, Play Again / Close) with real-time %
- Active tree name, detection threshold, and trunk RGB
- Live 5-slot Queue [S1..S5], next action (LEFT A / RIGHT D), real dt vs target ms, and active Guard

Uses Win32 `WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE` so all mouse clicks pass
straight through to Roblox without stealing focus, and `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`
so `mss` screen capture NEVER sees the overlay (0.00 pixel diff).
"""

import ctypes
import tkinter as tk
from typing import Any, Dict

import mss

# Win32 window style & display affinity constants
GWL_EXSTYLE = -20
GA_ROOT = 2
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

TRANSPARENT_KEY = "#010203"
FONT_FAMILY = "Segoe UI"


def _get_target_rect(config: dict) -> tuple[int, int, int, int]:
    """Return (left, top, width, height) for the configured capture region or monitor."""
    region = config.get("window_region")
    if isinstance(region, dict) and all(k in region for k in ("left", "top", "width", "height")):
        return (
            int(region["left"]),
            int(region["top"]),
            int(region["width"]),
            int(region["height"]),
        )
    mss_cls = getattr(mss, "MSS", mss.mss)
    with mss_cls() as sct:
        mon_idx = int(config.get("monitor_index", 1))
        if mon_idx >= len(sct.monitors) or mon_idx < 1:
            mon_idx = 1
        mon = sct.monitors[mon_idx]
        return int(mon["left"]), int(mon["top"]), int(mon["width"]), int(mon["height"])


class WinGameOverlay:
    """Fullscreen borderless click-through Tk Toplevel invisible to mss capture."""

    def __init__(self, master: tk.Misc, config: dict, shared_state: dict) -> None:
        self.config = config
        self.shared_state = shared_state
        self._closed = False
        self._visible = True

        self.left, self.top, self.width, self.height = _get_target_rect(config)

        self.win = tk.Toplevel(master)
        self.win.overrideredirect(True)
        self.win.geometry(f"{self.width}x{self.height}+{self.left}+{self.top}")
        self.win.configure(bg=TRANSPARENT_KEY)
        self.win.wm_attributes("-topmost", True)
        self.win.wm_attributes("-transparentcolor", TRANSPARENT_KEY)

        self.canvas = tk.Canvas(
            self.win,
            width=self.width,
            height=self.height,
            bg=TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        self.win.update_idletasks()
        self._apply_win32_flags()

    def _apply_win32_flags(self) -> None:
        """Enable click-through, non-activating topmost style and exclude from screen capture."""
        try:
            user32 = ctypes.windll.user32
            child_hwnd = int(self.win.winfo_id())
            hwnd = int(user32.GetAncestor(child_hwnd, GA_ROOT)) or child_hwnd

            ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            new_style = (
                ex_style
                | WS_EX_LAYERED
                | WS_EX_TRANSPARENT
                | WS_EX_TOPMOST
                | WS_EX_TOOLWINDOW
                | WS_EX_NOACTIVATE
            )
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
            # Critical: hide overlay from mss / Desktop Duplication / BitBlt screen capture
            user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        except Exception as exc:
            print(f"[OVERLAY] Warning applying Win32 flags: {exc}")

    def _draw_pill_text(
        self,
        x: float,
        y: float,
        text: str,
        fg: str = "#ffffff",
        size: int = 10,
        bold: bool = True,
        bg: str = "#0b0f19",
        anchor: str = "nw",
        pad_x: int = 5,
        pad_y: int = 2,
    ) -> None:
        weight = "bold" if bold else "normal"
        tid = self.canvas.create_text(
            x,
            y,
            text=text,
            fill=fg,
            font=(FONT_FAMILY, size, weight),
            anchor=anchor,
        )
        if bg:
            bbox = self.canvas.bbox(tid)
            if bbox:
                rid = self.canvas.create_rectangle(
                    bbox[0] - pad_x,
                    bbox[1] - pad_y,
                    bbox[2] + pad_x,
                    bbox[3] + pad_y,
                    fill=bg,
                    outline="",
                )
                self.canvas.tag_lower(rid, tid)

    def refresh(self) -> None:
        if self._closed:
            return
        try:
            if not self.shared_state.get("show_overlay", True):
                if self._visible:
                    self.win.withdraw()
                    self._visible = False
                return
            if not self._visible:
                self.win.deiconify()
                self._visible = True
                self._apply_win32_flags()
            self._redraw()
        except tk.TclError:
            self._closed = True

    def _redraw(self) -> None:
        c = self.canvas
        c.delete("all")

        w = float(self.width)
        h = float(self.height)
        ov: Dict[str, Any] = self.shared_state.get("overlay_data") or {}
        rois = self.config.get("rois", {})
        timer_roi = self.config.get("detection", {}).get("timer_bar_roi", [0.36, 0.187, 0.64, 0.214])

        # ── 1. Timer Bar ROI (yellow) ───────────────────────────
        tx1, ty1, tx2, ty2 = (
            timer_roi[0] * w,
            timer_roi[1] * h,
            timer_roi[2] * w,
            timer_roi[3] * h,
        )
        c.create_rectangle(tx1, ty1, tx2, ty2, outline="#facc15", width=2)
        t_pct = float(ov.get("timer_pct", self.shared_state.get("timer_pct", 0.0)))
        self._draw_pill_text(tx2 + 8, ty1 + 2, f"Timer {t_pct:.0f}%", fg="#facc15", size=10)

        # ── 2. Trunk S6 ROI (cyan) ──────────────────────────────
        if "trunk_seg6" in rois:
            r = rois["trunk_seg6"]
            rx1, ry1, rx2, ry2 = r[0] * w, r[1] * h, r[2] * w, r[3] * h
            c.create_rectangle(rx1, ry1, rx2, ry2, outline="#38bdf8", width=2)
            rgb = ov.get("trunk_rgb", (0, 0, 0))
            d_tr = float(ov.get("d_trunk", 0.0))
            self._draw_pill_text(
                rx1,
                ry2 + 6,
                f"RGB({rgb[0]},{rgb[1]},{rgb[2]}) dT:{d_tr:.1f}",
                fg="#38bdf8",
                size=9,
            )

        # ── 3. Tri-Sensor 3 Pairs (S6, S5, S4) ──────────────────
        s6_l = float(ov.get("s6_left_pct", 0.0))
        s6_r = float(ov.get("s6_right_pct", 0.0))
        s5_l = float(ov.get("s5_left_pct", 0.0))
        s5_r = float(ov.get("s5_right_pct", 0.0))
        s4_l = float(ov.get("s4_left_pct", 0.0))
        s4_r = float(ov.get("s4_right_pct", 0.0))
        s6_br = ov.get("s6_branch")
        thresh_pct = float(ov.get("thresh_pct", 6.0))

        tri_boxes = [
            ("seg6_left",  "S6-L", s6_l, "L", (s6_br == "L") or (s6_l >= thresh_pct), "#ef4444", "#22c55e", 3),
            ("seg6_right", "S6-R", s6_r, "R", (s6_br == "R") or (s6_r >= thresh_pct), "#ef4444", "#22c55e", 3),
            ("seg5_left",  "S5-L", s5_l, "L", s5_l >= 45.0, "#f97316", "#38bdf8", 2),
            ("seg5_right", "S5-R", s5_r, "R", s5_r >= 45.0, "#f97316", "#38bdf8", 2),
            ("seg4_left",  "S4-L", s4_l, "L", s4_l >= 55.0, "#eab308", "#a855f7", 2),
            ("seg4_right", "S4-R", s4_r, "R", s4_r >= 55.0, "#eab308", "#a855f7", 2),
        ]
        for key, tag, pct, side_code, is_hit, hit_hex, idle_hex, lw in tri_boxes:
            if key not in rois:
                continue
            r = rois[key]
            rx1, ry1, rx2, ry2 = r[0] * w, r[1] * h, r[2] * w, r[3] * h
            col = hit_hex if is_hit else idle_hex
            c.create_rectangle(rx1, ry1, rx2, ry2, outline=col, width=lw if is_hit else max(1, lw - 1))

            lbl = f"{tag}: {pct:.0f}%{'!' if is_hit else ''}"
            if side_code == "L":
                self._draw_pill_text(rx1 - 8, (ry1 + ry2) / 2.0, lbl, fg=col, size=9, anchor="e")
            else:
                self._draw_pill_text(rx2 + 8, (ry1 + ry2) / 2.0, lbl, fg=col, size=9, anchor="w")

        # ── 4. Subtle Auto-Restart ROI Guides ───────────────────
        ar = self.config.get("auto_restart") or {}
        if ar.get("enabled", False):
            for rk, rcol, rlbl in (
                ("play_again_roi", "#22c55e", "Play Again"),
                ("close_roi", "#ef4444", "Close"),
            ):
                if rk in ar:
                    rr = ar[rk]
                    c.create_rectangle(
                        rr[0] * w,
                        rr[1] * h,
                        rr[2] * w,
                        rr[3] * h,
                        outline=rcol,
                        width=1,
                        dash=(4, 4),
                    )
                    self._draw_pill_text(rr[0] * w, rr[1] * h - 4, rlbl, fg=rcol, size=8, anchor="sw")

        # ── 5. Top-Center Live Brain & Decision HUD ─────────────
        hud_w = 500.0
        hud_h = 96.0
        hud_x = (w - hud_w) / 2.0
        hud_y = max(24.0, ty1 - hud_h - 14.0)

        c.create_rectangle(
            hud_x,
            hud_y,
            hud_x + hud_w,
            hud_y + hud_h,
            fill="#0b0f19",
            outline="#38bdf8",
            width=1.5,
        )

        status = str(self.shared_state.get("status_text", "PAUSED"))
        active = bool(self.shared_state.get("active", False))
        if status == "PLAY AGAIN...":
            status_str, status_col = "↻ กำลังกดเริ่มใหม่", "#93c5fd"
        elif active:
            status_str, status_col = "● กำลังสับ", "#4ade80"
        else:
            status_str, status_col = "⏸ พักอยู่ [F6]", "#facc15"

        tree_str = str(self.shared_state.get("current_tree", "กำลังตรวจจับต้นไม้..."))
        c.create_text(
            hud_x + 12,
            hud_y + 10,
            text=status_str,
            fill=status_col,
            font=(FONT_FAMILY, 10, "bold"),
            anchor="nw",
        )
        c.create_text(
            hud_x + 125,
            hud_y + 10,
            text=f"🌲 {tree_str} | เกณฑ์ {thresh_pct:.1f}%",
            fill="#e2e8f0",
            font=(FONT_FAMILY, 10, "bold"),
            anchor="nw",
        )

        # Live Queue slots [S1..S5]
        q = ov.get("queue") or [None, None, None, None, None]
        qx = hud_x + 12
        qy = hud_y + 38
        c.create_text(qx, qy + 2, text="คิว:", fill="#94a3b8", font=(FONT_FAMILY, 10, "bold"), anchor="nw")
        qx += 38
        for idx, slot in enumerate(q):
            is_danger = idx < 2 and slot is not None
            txt = f"S{idx + 1}:{slot or '-'}"
            fg = "#ffffff" if slot else "#64748b"
            bg = "#dc2626" if is_danger else ("#1d4ed8" if slot else "#1e293b")
            self._draw_pill_text(qx, qy + 2, txt, fg=fg, size=9, bg=bg, pad_x=6, pad_y=2)
            qx += 62

        # Action & timing line
        chosen = ov.get("chosen_side", "L")
        action_txt = "⬅ ซ้าย (A)" if chosen == "L" else "➡ ขวา (D)"
        action_col = "#38bdf8" if chosen == "L" else "#f472b6"
        dt_ms = float(ov.get("dt_ms", self.shared_state.get("last_dt_ms", 0.0)))
        target_ms = float(ov.get("target_ms", 0.0))
        guard = ov.get("guard", "")
        guard_txt = f" | 🛡 {guard}" if guard else ""
        chops = int(self.shared_state.get("round_chops", 0))
        t_goal = int(ov.get("target_score", self.shared_state.get("target_score", 0)))
        goal_txt = f"/{t_goal}" if t_goal > 0 else "/MAX"

        c.create_text(
            hud_x + 12,
            hud_y + 68,
            text=f"ตัดสินใจ: {action_txt} | {chops}{goal_txt} | {dt_ms:.0f}ms (เป้า {target_ms:.0f}ms){guard_txt}",
            fill=action_col,
            font=(FONT_FAMILY, 10, "bold"),
            anchor="nw",
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.win.destroy()
        except Exception:
            pass
