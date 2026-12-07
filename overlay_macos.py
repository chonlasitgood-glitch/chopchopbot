"""Transparent, Click-Through, Capture-Invisible Live Overlay for macOS (v8.2).

Draws directly on top of the Roblox window showing:
- Live ROI boxes (seg6_left, seg6_right, trunk_seg6, timer_bar) with real-time %
- Active tree name, detection threshold, and trunk RGB
- Live 5-slot Queue [S1..S5], next action (LEFT A / RIGHT D), real dt vs target ms, and active Guard

Uses `NSWindowSharingNone` so `mss` screen capture NEVER sees the overlay (0.00 pixel diff),
and `setIgnoresMouseEvents_(True)` so all mouse clicks pass straight through to Roblox.
"""

from typing import Any, Dict

import AppKit
import Foundation
import objc


def _color(hex_str: str, alpha: float = 1.0) -> AppKit.NSColor:
    h = hex_str.lstrip("#")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


def _draw_text(
    text: str,
    x: float,
    y: float,
    fg_hex: str = "#ffffff",
    size: float = 12.0,
    bold: bool = True,
    bg_hex: str = "#000000",
    bg_alpha: float = 0.72,
    pad_x: float = 5.0,
    pad_y: float = 2.0,
) -> None:
    font = (
        AppKit.NSFont.boldSystemFontOfSize_(size)
        if bold
        else AppKit.NSFont.systemFontOfSize_(size)
    )
    attrs = {
        AppKit.NSForegroundColorAttributeName: _color(fg_hex),
        AppKit.NSFontAttributeName: font,
    }
    ns_str = Foundation.NSAttributedString.alloc().initWithString_attributes_(text, attrs)
    sz = ns_str.size()
    if bg_hex and bg_alpha > 0:
        _color(bg_hex, bg_alpha).setFill()
        pill = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            Foundation.NSMakeRect(x - pad_x, y - pad_y, sz.width + pad_x * 2, sz.height + pad_y * 2),
            4.0,
            4.0,
        )
        pill.fill()
    ns_str.drawAtPoint_(Foundation.NSMakePoint(x, y))


class _OverlayView(AppKit.NSView):
    def initWithFrame_config_state_(self, frame, config: dict, shared_state: dict):
        self = objc.super(_OverlayView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.config = config
        self.shared_state = shared_state
        return self

    def isFlipped(self):
        # Top-left origin (matches screen & normalized ROI coordinates 1:1!)
        return True

    def drawRect_(self, _dirty_rect):
        AppKit.NSColor.clearColor().set()
        AppKit.NSRectFill(self.bounds())

        if not self.shared_state.get("show_overlay", True):
            return

        w = float(self.bounds().size.width)
        h = float(self.bounds().size.height)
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
        _color("#facc15", 0.85).setStroke()
        p = AppKit.NSBezierPath.bezierPathWithRect_(Foundation.NSMakeRect(tx1, ty1, tx2 - tx1, ty2 - ty1))
        p.setLineWidth_(1.5)
        p.stroke()
        t_pct = float(ov.get("timer_pct", self.shared_state.get("timer_pct", 0.0)))
        _draw_text(f"Timer {t_pct:.0f}%", tx2 + 6, ty1 + 2, "#facc15", 11.0)

        # ── 2. Trunk S6 ROI (cyan) ──────────────────────────────
        if "trunk_seg6" in rois:
            r = rois["trunk_seg6"]
            rx, ry, rw, rh = r[0] * w, r[1] * h, (r[2] - r[0]) * w, (r[3] - r[1]) * h
            _color("#38bdf8", 0.85).setStroke()
            bp = AppKit.NSBezierPath.bezierPathWithRect_(Foundation.NSMakeRect(rx, ry, rw, rh))
            bp.setLineWidth_(1.5)
            bp.stroke()
            rgb = ov.get("trunk_rgb", (0, 0, 0))
            d_tr = float(ov.get("d_trunk", 0.0))
            _draw_text(
                f"RGB({rgb[0]},{rgb[1]},{rgb[2]}) dT:{d_tr:.1f}",
                rx,
                ry + rh + 4,
                "#38bdf8",
                10.0,
            )

        # ── 3. Tri-Sensor 3 Pairs (S6 Primary, S5 Mid-Sky, S4 Lower Safety) ─
        s6_l = float(ov.get("s6_left_pct", 0.0))
        s6_r = float(ov.get("s6_right_pct", 0.0))
        s5_l = float(ov.get("s5_left_pct", 0.0))
        s5_r = float(ov.get("s5_right_pct", 0.0))
        s4_l = float(ov.get("s4_left_pct", 0.0))
        s4_r = float(ov.get("s4_right_pct", 0.0))
        s6_br = ov.get("s6_branch")
        thresh_pct = float(ov.get("thresh_pct", 6.0))

        tri_boxes = [
            ("seg6_left",  "S6-L", s6_l, "L", (s6_br == "L") or (s6_l >= thresh_pct), "#ef4444", "#22c55e", 2.4),
            ("seg6_right", "S6-R", s6_r, "R", (s6_br == "R") or (s6_r >= thresh_pct), "#ef4444", "#22c55e", 2.4),
            ("seg5_left",  "S5-L", s5_l, "L", s5_l >= 45.0, "#f97316", "#38bdf8", 1.6),
            ("seg5_right", "S5-R", s5_r, "R", s5_r >= 45.0, "#f97316", "#38bdf8", 1.6),
            ("seg4_left",  "S4-L", s4_l, "L", s4_l >= 55.0, "#eab308", "#a855f7", 1.4),
            ("seg4_right", "S4-R", s4_r, "R", s4_r >= 55.0, "#eab308", "#a855f7", 1.4),
        ]
        for key, tag, pct, side_code, is_hit, hit_hex, idle_hex, lw in tri_boxes:
            if key not in rois:
                continue
            r = rois[key]
            rx, ry, rw, rh = r[0] * w, r[1] * h, (r[2] - r[0]) * w, (r[3] - r[1]) * h
            col_hex = hit_hex if is_hit else idle_hex
            _color(col_hex, 0.22 if is_hit else 0.06).setFill()
            AppKit.NSBezierPath.fillRect_(Foundation.NSMakeRect(rx, ry, rw, rh))
            _color(col_hex, 0.92).setStroke()
            bp = AppKit.NSBezierPath.bezierPathWithRect_(Foundation.NSMakeRect(rx, ry, rw, rh))
            bp.setLineWidth_(lw if is_hit else max(1.2, lw - 0.6))
            bp.stroke()

            lbl = f"{tag}: {pct:.0f}%{'!' if is_hit else ''}"
            lx = (rx - 84) if side_code == "L" else (rx + rw + 6)
            _draw_text(lbl, lx, ry + rh * 0.30, col_hex, 10.5)

        # ── 4. Top-Center Live Brain & Decision HUD ─────────────
        hud_w = 450.0
        hud_h = 84.0
        hud_x = (w - hud_w) / 2.0
        hud_y = max(32.0, ty1 - hud_h - 14.0)

        _color("#0b0f19", 0.82).setFill()
        hud_bg = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            Foundation.NSMakeRect(hud_x, hud_y, hud_w, hud_h), 10.0, 10.0
        )
        hud_bg.fill()
        _color("#38bdf8", 0.55).setStroke()
        hud_bg.setLineWidth_(1.2)
        hud_bg.stroke()

        active = bool(self.shared_state.get("active", False))
        status_str = "● กำลังสับ" if active else "⏸ พักอยู่ [F6]"
        status_col = "#4ade80" if active else "#facc15"
        tree_str = str(self.shared_state.get("current_tree", "กำลังตรวจจับต้นไม้..."))

        _draw_text(status_str, hud_x + 12, hud_y + 8, status_col, 11.0, bg_alpha=0.0)
        _draw_text(f"🌲 {tree_str} | เกณฑ์ {thresh_pct:.1f}%", hud_x + 108, hud_y + 8, "#e2e8f0", 11.0, bg_alpha=0.0)

        # Live Queue slots [S1..S5]
        q = ov.get("queue") or [None, None, None, None, None]
        qx = hud_x + 12
        qy = hud_y + 32
        _draw_text("คิว:", qx, qy + 1, "#94a3b8", 10.5, bg_alpha=0.0)
        qx += 32
        for idx, slot in enumerate(q):
            is_danger = idx < 2 and slot is not None
            txt = f"S{idx+1}:{slot or '-'}"
            fg = "#ffffff" if slot else "#64748b"
            bg = "#dc2626" if is_danger else ("#1d4ed8" if slot else "#1e293b")
            _draw_text(txt, qx, qy + 1, fg, 10.5, bg_hex=bg, bg_alpha=0.9, pad_x=5, pad_y=1)
            qx += 56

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

        _draw_text(
            f"ตัดสินใจ: {action_txt} | {chops}{goal_txt} | {dt_ms:.0f}ms (เป้า {target_ms:.0f}ms){guard_txt}",
            hud_x + 12,
            hud_y + 58,
            action_col,
            10.8,
            bg_alpha=0.0,
        )


class MacGameOverlay:
    """Manages a fullscreen borderless click-through NSWindow invisible to mss capture."""

    def __init__(self, config: dict, shared_state: dict) -> None:
        self.config = config
        self.shared_state = shared_state

        screen = AppKit.NSScreen.mainScreen()
        sf = screen.frame() if screen else Foundation.NSMakeRect(0, 0, 1440, 900)

        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            sf,
            AppKit.NSWindowStyleMaskBorderless,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(AppKit.NSColor.clearColor())
        self.window.setHasShadow_(False)
        self.window.setIgnoresMouseEvents_(True)
        self.window.setLevel_(AppKit.NSFloatingWindowLevel)
        self.window.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorStationary
        )
        # Critical: hide overlay from mss / CoreGraphics screen capture!
        self.window.setSharingType_(AppKit.NSWindowSharingNone)

        self.view = _OverlayView.alloc().initWithFrame_config_state_(
            Foundation.NSMakeRect(0, 0, sf.size.width, sf.size.height),
            config,
            shared_state,
        )
        self.window.setContentView_(self.view)
        self.window.orderFront_(None)

    def refresh(self) -> None:
        if self.shared_state.get("show_overlay", True):
            if not self.window.isVisible():
                self.window.orderFront_(None)
            self.view.setNeedsDisplay_(True)
        else:
            if self.window.isVisible():
                self.window.orderOut_(None)

    def close(self) -> None:
        try:
            self.window.close()
        except Exception:
            pass
