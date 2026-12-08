"""Standalone macOS Auto-Clicker with Always-On-Top Control Panel & Draggable Target Box.

Features:
- Always-on-top dark control panel (native macOS AppKit)
- Visible target frame overlay showing the exact click location:
    * Drag the target box directly to any spot on screen while unlocked/paused
    * Automatically becomes click-through while clicking so clicks pass right through
- Adjustable speed (1..100 CPS presets + fine +/- ms control + optional natural jitter)
- Global Hotkeys:
    * F6 : Start clicking (or toggle Start/Stop)
    * F7 : Stop clicking immediately
    * F8 : Quit program
"""

import random
import sys
import threading
import time
from typing import Optional

if sys.platform == "win32":
    from auto_clicker_win32 import WinAutoClickerApp

    if __name__ == "__main__":
        WinAutoClickerApp().run()
    raise SystemExit(0)

import AppKit
import Foundation
import Quartz
import objc
from pynput import keyboard as pynput_kb


def _color(hex_str: str, alpha: float = 1.0) -> AppKit.NSColor:
    h = hex_str.lstrip("#")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


def _make_box(frame, bg_hex: str, border_hex: Optional[str] = None, radius: float = 8.0) -> AppKit.NSView:
    view = AppKit.NSView.alloc().initWithFrame_(frame)
    view.setWantsLayer_(True)
    layer = view.layer()
    layer.setBackgroundColor_(_color(bg_hex).CGColor())
    layer.setCornerRadius_(radius)
    if border_hex:
        layer.setBorderWidth_(1.0)
        layer.setBorderColor_(_color(border_hex).CGColor())
    return view


def _make_label(
    frame,
    text: str,
    fg_hex: str = "#f4f4f5",
    size: float = 12.0,
    bold: bool = False,
    align: int = AppKit.NSTextAlignmentLeft,
    bg_hex: Optional[str] = None,
    radius: float = 0.0,
) -> AppKit.NSTextField:
    lbl = AppKit.NSTextField.alloc().initWithFrame_(frame)
    lbl.setStringValue_(text)
    lbl.setBezeled_(False)
    lbl.setEditable_(False)
    lbl.setSelectable_(False)
    lbl.setAlignment_(align)
    lbl.setTextColor_(_color(fg_hex))
    font = AppKit.NSFont.boldSystemFontOfSize_(size) if bold else AppKit.NSFont.systemFontOfSize_(size)
    lbl.setFont_(font)
    lbl.setDrawsBackground_(False)
    if bg_hex:
        lbl.setWantsLayer_(True)
        lbl.layer().setBackgroundColor_(_color(bg_hex).CGColor())
        if radius > 0:
            lbl.layer().setCornerRadius_(radius)
    return lbl


def _set_button_title(
    btn: AppKit.NSButton, title: str, fg_hex: str = "#ffffff", size: float = 11.5, bold: bool = False
) -> None:
    font = AppKit.NSFont.boldSystemFontOfSize_(size) if bold else AppKit.NSFont.systemFontOfSize_(size)
    pstyle = AppKit.NSMutableParagraphStyle.alloc().init()
    pstyle.setAlignment_(AppKit.NSTextAlignmentCenter)
    attrs = {
        AppKit.NSForegroundColorAttributeName: _color(fg_hex),
        AppKit.NSFontAttributeName: font,
        AppKit.NSParagraphStyleAttributeName: pstyle,
    }
    btn.setAttributedTitle_(Foundation.NSAttributedString.alloc().initWithString_attributes_(title, attrs))


def _make_button(
    frame,
    title: str,
    target,
    action: str,
    bg_hex: str,
    fg_hex: str = "#ffffff",
    size: float = 11.5,
    bold: bool = False,
    radius: float = 6.0,
) -> AppKit.NSButton:
    btn = AppKit.NSButton.alloc().initWithFrame_(frame)
    btn.setBordered_(False)
    btn.setButtonType_(AppKit.NSButtonTypeMomentaryChange)
    btn.setTarget_(target)
    btn.setAction_(action)
    btn.setWantsLayer_(True)
    btn.layer().setBackgroundColor_(_color(bg_hex).CGColor())
    btn.layer().setCornerRadius_(radius)
    _set_button_title(btn, title, fg_hex, size, bold)
    return btn


def _send_click(x: float, y: float, right_click: bool = False) -> None:
    """Send a fast low-level Quartz HID mouse click at logical screen point (x, y)."""
    pt = (float(x), float(y))
    if right_click:
        down_t, up_t, btn = (
            Quartz.kCGEventRightMouseDown,
            Quartz.kCGEventRightMouseUp,
            Quartz.kCGMouseButtonRight,
        )
    else:
        down_t, up_t, btn = (
            Quartz.kCGEventLeftMouseDown,
            Quartz.kCGEventLeftMouseUp,
            Quartz.kCGMouseButtonLeft,
        )
    move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, btn)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
    down = Quartz.CGEventCreateMouseEvent(None, down_t, pt, btn)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    up = Quartz.CGEventCreateMouseEvent(None, up_t, pt, btn)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def _get_cursor_pos() -> tuple:
    """Return current cursor (x, y) in top-left Quartz logical screen points."""
    ev = Quartz.CGEventCreate(None)
    loc = Quartz.CGEventGetLocation(ev)
    return float(loc.x), float(loc.y)


class _TargetBoxView(AppKit.NSView):
    """Draws the visible target crosshair box on screen."""

    def initWithFrame_state_(self, frame, state: dict):
        self = objc.super(_TargetBoxView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.state = state
        return self

    def drawRect_(self, _dirty):
        AppKit.NSColor.clearColor().set()
        AppKit.NSRectFill(self.bounds())

        w = float(self.bounds().size.width)
        h = float(self.bounds().size.height)
        cx, cy = w / 2.0, h / 2.0
        active = bool(self.state.get("active", False))

        col_hex = "#22c55e" if active else "#ef4444"
        fill_alpha = 0.16 if active else 0.14

        # Rounded outer target box
        rect = Foundation.NSMakeRect(2, 2, w - 4, h - 4)
        path = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 8.0, 8.0)
        _color(col_hex, fill_alpha).setFill()
        path.fill()
        _color(col_hex, 0.95).setStroke()
        path.setLineWidth_(2.5)
        path.stroke()

        # Crosshair lines
        cross = AppKit.NSBezierPath.bezierPath()
        cross.moveToPoint_(Foundation.NSMakePoint(cx - 12, cy))
        cross.lineToPoint_(Foundation.NSMakePoint(cx + 12, cy))
        cross.moveToPoint_(Foundation.NSMakePoint(cx, cy - 12))
        cross.lineToPoint_(Foundation.NSMakePoint(cx, cy + 12))
        cross.setLineWidth_(1.8)
        cross.stroke()

        # Center dot (exact click pixel)
        dot = AppKit.NSBezierPath.bezierPathWithOvalInRect_(Foundation.NSMakeRect(cx - 3.5, cy - 3.5, 7, 7))
        _color("#ffffff", 0.95).setFill()
        dot.fill()


class _TargetBoxWindow:
    """Draggable floating target frame that becomes click-through while clicking."""

    BOX_SIZE = 56.0

    def __init__(self, state: dict) -> None:
        self.state = state
        screen = AppKit.NSScreen.mainScreen()
        sf = screen.frame() if screen else Foundation.NSMakeRect(0, 0, 1440, 900)
        self.screen_h = float(sf.size.height)

        init_x = float(state.get("target_x", sf.size.width / 2.0))
        init_y = float(state.get("target_y", sf.size.height / 2.0))
        state["target_x"] = init_x
        state["target_y"] = init_y

        cocoa_x = init_x - self.BOX_SIZE / 2.0
        cocoa_y = self.screen_h - init_y - self.BOX_SIZE / 2.0

        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            Foundation.NSMakeRect(cocoa_x, cocoa_y, self.BOX_SIZE, self.BOX_SIZE),
            AppKit.NSWindowStyleMaskBorderless,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(AppKit.NSColor.clearColor())
        self.window.setHasShadow_(False)
        self.window.setLevel_(AppKit.NSFloatingWindowLevel)
        self.window.setMovableByWindowBackground_(True)
        self.window.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorStationary
        )

        self.view = _TargetBoxView.alloc().initWithFrame_state_(
            Foundation.NSMakeRect(0, 0, self.BOX_SIZE, self.BOX_SIZE), state
        )
        self.window.setContentView_(self.view)
        self.window.orderFront_(None)

    def sync_from_window(self) -> None:
        """Read current box center (in Quartz top-left coordinates) into state."""
        f = self.window.frame()
        cx = float(f.origin.x) + float(f.size.width) / 2.0
        cy = self.screen_h - (float(f.origin.y) + float(f.size.height) / 2.0)
        self.state["target_x"] = cx
        self.state["target_y"] = cy

    def move_to_quartz(self, x: float, y: float) -> None:
        cocoa_x = float(x) - self.BOX_SIZE / 2.0
        cocoa_y = self.screen_h - float(y) - self.BOX_SIZE / 2.0
        self.window.setFrameOrigin_(Foundation.NSMakePoint(cocoa_x, cocoa_y))
        self.state["target_x"] = float(x)
        self.state["target_y"] = float(y)

    def refresh(self) -> None:
        follow = bool(self.state.get("follow_cursor", False))
        active = bool(self.state.get("active", False))
        show_box = bool(self.state.get("show_box", True))

        if not show_box:
            if self.window.isVisible():
                self.window.orderOut_(None)
            return

        if not self.window.isVisible():
            self.window.orderFront_(None)

        if follow:
            cx, cy = _get_cursor_pos()
            self.move_to_quartz(cx, cy)
            self.window.setIgnoresMouseEvents_(True)
        else:
            # Click-through when active so clicks pass straight into the target window;
            # draggable when paused so user can drag the box directly with the mouse!
            self.window.setIgnoresMouseEvents_(active)
            if not active:
                self.sync_from_window()

        self.view.setNeedsDisplay_(True)

    def close(self) -> None:
        try:
            self.window.close()
        except Exception:
            pass


class _ClickerController(Foundation.NSObject):
    def initWithState_(self, state: dict):
        self = objc.super(_ClickerController, self).init()
        if self is None:
            return None
        self.state = state
        self.window = None
        self.target_box = None
        self.widgets = {}
        self._last_active = None
        return self

    def buildWindow(self):
        w, h = 340, 445
        screen = AppKit.NSScreen.mainScreen()
        sf = screen.visibleFrame() if screen else Foundation.NSMakeRect(0, 0, 1440, 900)
        x = sf.origin.x + 28
        y = sf.origin.y + sf.size.height - h - 28

        style = (
            AppKit.NSWindowStyleMaskTitled
            | AppKit.NSWindowStyleMaskClosable
            | AppKit.NSWindowStyleMaskMiniaturizable
        )
        win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            Foundation.NSMakeRect(x, y, w, h), style, AppKit.NSBackingStoreBuffered, False
        )
        win.setTitle_("Auto Clicker Pro")
        win.setBackgroundColor_(_color("#0f1117"))
        win.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        win.setLevel_(AppKit.NSFloatingWindowLevel)
        win.setDelegate_(self)
        self.window = win

        c = win.contentView()
        pad = 16
        iw = w - pad * 2
        cy = h - 16

        # ── Header ──────────────────────────────────────────────
        cy -= 28
        c.addSubview_(_make_label(Foundation.NSMakeRect(pad, cy, 165, 24), "Auto Clicker", "#f4f4f5", 15, True))
        status_lbl = _make_label(
            Foundation.NSMakeRect(w - pad - 115, cy + 2, 115, 22),
            "⏸ พร้อมทำงาน",
            "#facc15",
            11,
            True,
            AppKit.NSTextAlignmentCenter,
            "#422006",
            5.0,
        )
        c.addSubview_(status_lbl)
        self.widgets["status_lbl"] = status_lbl

        # ── Live Stats Card ─────────────────────────────────────
        cy -= 12 + 64
        stat_card = _make_box(Foundation.NSMakeRect(pad, cy, iw, 64), "#1a1d27", "#2c3142")
        stat_card.addSubview_(_make_label(Foundation.NSMakeRect(12, 42, 120, 16), "จำนวนคลิก", "#9ca3af", 10))
        clicks_lbl = _make_label(Foundation.NSMakeRect(12, 8, 150, 32), "0", "#4ade80", 24, True)
        stat_card.addSubview_(clicks_lbl)
        self.widgets["clicks_lbl"] = clicks_lbl

        pos_lbl = _make_label(
            Foundation.NSMakeRect(iw - 140, 38, 128, 18),
            "เป้า: (720, 450)",
            "#38bdf8",
            10.5,
            True,
            AppKit.NSTextAlignmentRight,
        )
        stat_card.addSubview_(pos_lbl)
        self.widgets["pos_lbl"] = pos_lbl

        cps_live_lbl = _make_label(
            Foundation.NSMakeRect(iw - 140, 14, 128, 18),
            "10.0 คลิก/วิ",
            "#cbd5e1",
            11,
            False,
            AppKit.NSTextAlignmentRight,
        )
        stat_card.addSubview_(cps_live_lbl)
        self.widgets["cps_live_lbl"] = cps_live_lbl
        c.addSubview_(stat_card)

        # ── Start / Stop Main Buttons (F6 / F7) ─────────────────
        cy -= 12 + 40
        half_w = (iw - 8) / 2.0
        start_btn = _make_button(
            Foundation.NSMakeRect(pad, cy, half_w, 40),
            "▶ เริ่มคลิก [F6]",
            self,
            "onStart:",
            "#16a34a",
            "#ffffff",
            12.5,
            True,
            7.0,
        )
        stop_btn = _make_button(
            Foundation.NSMakeRect(pad + half_w + 8, cy, half_w, 40),
            "⏹ หยุดคลิก [F7]",
            self,
            "onStop:",
            "#dc2626",
            "#ffffff",
            12.5,
            True,
            7.0,
        )
        c.addSubview_(start_btn)
        c.addSubview_(stop_btn)
        self.widgets["start_btn"] = start_btn
        self.widgets["stop_btn"] = stop_btn

        # ── Speed Control Card ──────────────────────────────────
        cy -= 12 + 96
        spd_card = _make_box(Foundation.NSMakeRect(pad, cy, iw, 96), "#1a1d27", "#2c3142")
        spd_card.addSubview_(
            _make_label(Foundation.NSMakeRect(12, 72, 160, 16), "ความเร็วคลิก (CPS / หน่วง ms)", "#9ca3af", 10, True)
        )
        ms_lbl = _make_label(
            Foundation.NSMakeRect(iw - 102, 72, 90, 16),
            "100 ms",
            "#38bdf8",
            10.5,
            True,
            AppKit.NSTextAlignmentRight,
        )
        spd_card.addSubview_(ms_lbl)
        self.widgets["ms_lbl"] = ms_lbl

        # Quick CPS Presets
        presets = [1, 5, 10, 20, 50]
        pw = (iw - 24 - 16) / 5.0
        self.widgets["preset_btns"] = {}
        for i, cps in enumerate(presets):
            px = 12 + i * (pw + 4)
            is_sel = abs(self.state["cps"] - cps) < 0.1
            b = _make_button(
                Foundation.NSMakeRect(px, 42, pw, 22),
                f"{cps}/วิ",
                self,
                "onPresetCps:",
                "#2563eb" if is_sel else "#222634",
                "#ffffff" if is_sel else "#cbd5e1",
                10,
                True,
                4.0,
            )
            b.setTag_(cps)
            spd_card.addSubview_(b)
            self.widgets["preset_btns"][cps] = b

        # Fine +/- buttons
        bw = (iw - 24 - 8) / 2.0
        spd_card.addSubview_(
            _make_button(Foundation.NSMakeRect(12, 10, bw, 24), "◀ ช้าลง", self, "onSlower:", "#222634", "#f4f4f5", 10.5)
        )
        spd_card.addSubview_(
            _make_button(
                Foundation.NSMakeRect(12 + bw + 8, 10, bw, 24), "เร็วขึ้น ▶", self, "onFaster:", "#222634", "#f4f4f5", 10.5
            )
        )
        c.addSubview_(spd_card)

        # ── Target Box Options Card ─────────────────────────────
        cy -= 12 + 96
        opt_card = _make_box(Foundation.NSMakeRect(pad, cy, iw, 96), "#1a1d27", "#2c3142")
        opt_card.addSubview_(
            _make_label(
                Foundation.NSMakeRect(12, 72, iw - 24, 16),
                "กรอบเป้าคลิก (ลากกรอบสีแดงบนจอไปวางจุดที่ต้องการ)",
                "#9ca3af",
                10,
                True,
            )
        )

        follow_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "คลิกตามเมาส์ (ไม่ล็อกจุด)", self, "onFollowToggle:"
        )
        follow_chk.setFrame_(Foundation.NSMakeRect(12, 46, 175, 20))
        follow_chk.setState_(AppKit.NSControlStateValueOff)
        opt_card.addSubview_(follow_chk)

        right_chk = AppKit.NSButton.checkboxWithTitle_target_action_("คลิกขวา", self, "onRightToggle:")
        right_chk.setFrame_(Foundation.NSMakeRect(iw - 86, 46, 76, 20))
        right_chk.setState_(AppKit.NSControlStateValueOff)
        opt_card.addSubview_(right_chk)

        jitter_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "สุ่มจังหวะเล็กน้อย (±15%)", self, "onJitterToggle:"
        )
        jitter_chk.setFrame_(Foundation.NSMakeRect(12, 24, 175, 20))
        jitter_chk.setState_(AppKit.NSControlStateValueOff)
        opt_card.addSubview_(jitter_chk)

        top_chk = AppKit.NSButton.checkboxWithTitle_target_action_("ลอยบนสุด", self, "onTopToggle:")
        top_chk.setFrame_(Foundation.NSMakeRect(iw - 86, 24, 76, 20))
        top_chk.setState_(AppKit.NSControlStateValueOn)
        opt_card.addSubview_(top_chk)

        show_chk = AppKit.NSButton.checkboxWithTitle_target_action_("แสดงกรอบเป้าบนจอ", self, "onShowBoxToggle:")
        show_chk.setFrame_(Foundation.NSMakeRect(12, 4, 180, 18))
        show_chk.setState_(AppKit.NSControlStateValueOn)
        opt_card.addSubview_(show_chk)
        c.addSubview_(opt_card)

        # ── Footer ──────────────────────────────────────────────
        cy -= 12 + 28
        c.addSubview_(
            _make_label(
                Foundation.NSMakeRect(pad, cy + 5, 215, 16),
                "F6: เริ่ม | F7: หยุด | F8: ปิดโปรแกรม",
                "#6b7280",
                10,
            )
        )
        c.addSubview_(
            _make_button(
                Foundation.NSMakeRect(w - pad - 76, cy, 76, 26),
                "ปิด [F8]",
                self,
                "onQuit:",
                "#7f1d1d",
                "#fecaca",
                10.5,
                True,
            )
        )

        win.makeKeyAndOrderFront_(None)

    def _update_preset_highlight(self):
        cur = float(self.state["cps"])
        for cps, btn in self.widgets.get("preset_btns", {}).items():
            is_sel = abs(cur - cps) < 0.2
            btn.layer().setBackgroundColor_(_color("#2563eb" if is_sel else "#222634").CGColor())
            _set_button_title(btn, f"{cps}/วิ", "#ffffff" if is_sel else "#cbd5e1", 10, True)

    def onStart_(self, _sender):
        self.state["active"] = True
        print("[CLICKER] STARTED")

    def onStop_(self, _sender):
        self.state["active"] = False
        print("[CLICKER] STOPPED")

    def onPresetCps_(self, sender):
        self.state["cps"] = float(sender.tag())
        self._update_preset_highlight()

    def onSlower_(self, _sender):
        cps = float(self.state["cps"])
        step = 5.0 if cps > 20 else (2.0 if cps > 5 else 0.5)
        self.state["cps"] = round(max(0.5, cps - step), 1)
        self._update_preset_highlight()

    def onFaster_(self, _sender):
        cps = float(self.state["cps"])
        step = 5.0 if cps >= 20 else (2.0 if cps >= 5 else 0.5)
        self.state["cps"] = round(min(100.0, cps + step), 1)
        self._update_preset_highlight()

    def onFollowToggle_(self, sender):
        self.state["follow_cursor"] = sender.state() == AppKit.NSControlStateValueOn

    def onRightToggle_(self, sender):
        self.state["right_click"] = sender.state() == AppKit.NSControlStateValueOn

    def onJitterToggle_(self, sender):
        self.state["jitter"] = sender.state() == AppKit.NSControlStateValueOn

    def onShowBoxToggle_(self, sender):
        self.state["show_box"] = sender.state() == AppKit.NSControlStateValueOn

    def onTopToggle_(self, sender):
        level = (
            AppKit.NSFloatingWindowLevel
            if sender.state() == AppKit.NSControlStateValueOn
            else AppKit.NSNormalWindowLevel
        )
        if self.window:
            self.window.setLevel_(level)

    def _stop_app(self):
        if self.target_box is not None:
            self.target_box.close()
        if self.window:
            self.window.close()
        AppKit.NSApp.stop_(None)
        ev = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeApplicationDefined,
            Foundation.NSMakePoint(0, 0),
            0,
            0,
            0,
            None,
            0,
            0,
            0,
        )
        AppKit.NSApp.postEvent_atStart_(ev, True)

    def onQuit_(self, _sender):
        self.state["active"] = False
        self.state["running"] = False
        self._stop_app()

    def windowWillClose_(self, _notification):
        self.state["active"] = False
        self.state["running"] = False
        if self.target_box is not None:
            self.target_box.close()
        AppKit.NSApp.stop_(None)

    def refresh_(self, _timer):
        if not self.state.get("running", True):
            self._stop_app()
            return

        if self.target_box is not None:
            self.target_box.refresh()

        active = bool(self.state.get("active", False))
        if active != self._last_active:
            self._last_active = active
            lbl = self.widgets["status_lbl"]
            if active:
                lbl.setStringValue_("● กำลังคลิก")
                lbl.layer().setBackgroundColor_(_color("#14532d").CGColor())
                lbl.setTextColor_(_color("#4ade80"))
            else:
                lbl.setStringValue_("⏸ หยุดพัก")
                lbl.layer().setBackgroundColor_(_color("#422006").CGColor())
                lbl.setTextColor_(_color("#facc15"))

        cps = max(0.5, float(self.state.get("cps", 10.0)))
        interval_ms = 1000.0 / cps
        self.widgets["clicks_lbl"].setStringValue_(f"{int(self.state.get('clicks', 0)):,}")
        self.widgets["cps_live_lbl"].setStringValue_(f"{cps:.1f} คลิก/วิ")
        self.widgets["ms_lbl"].setStringValue_(f"{interval_ms:.0f} ms")
        tx = int(round(float(self.state.get("target_x", 0))))
        ty = int(round(float(self.state.get("target_y", 0))))
        self.widgets["pos_lbl"].setStringValue_(f"เป้า: ({tx}, {ty})")


class AutoClickerApp:
    def __init__(self) -> None:
        self.state = {
            "running": True,
            "active": False,
            "cps": 10.0,
            "clicks": 0,
            "target_x": 720.0,
            "target_y": 450.0,
            "follow_cursor": False,
            "right_click": False,
            "jitter": False,
            "show_box": True,
        }

        self.app = AppKit.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)

        self.controller = _ClickerController.alloc().initWithState_(self.state)
        self.controller.buildWindow()

        self.target_box = _TargetBoxWindow(self.state)
        self.controller.target_box = self.target_box

        self._pressed = set()
        self._hotkey_listener = pynput_kb.Listener(
            on_press=self._on_key_press, on_release=self._on_key_release
        )
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()

        self._click_thread = threading.Thread(target=self._click_loop, daemon=True)
        self._click_thread.start()

        self.timer = Foundation.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.06, self.controller, "refresh:", None, True
        )

    def _on_key_press(self, key) -> None:
        name = key.name.lower() if isinstance(key, pynput_kb.Key) else ""
        if not name or name in self._pressed:
            return
        self._pressed.add(name)
        if name == "f6":
            self.state["active"] = not self.state["active"]
            print(f"[CLICKER] F6 -> {'STARTED' if self.state['active'] else 'STOPPED'}")
        elif name == "f7":
            self.state["active"] = False
            print("[CLICKER] F7 -> STOPPED")
        elif name == "f8":
            self.state["active"] = False
            self.state["running"] = False
            print("[CLICKER] F8 -> QUIT")

    def _on_key_release(self, key) -> None:
        name = key.name.lower() if isinstance(key, pynput_kb.Key) else ""
        self._pressed.discard(name)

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

    def run(self) -> None:
        self.app.activateIgnoringOtherApps_(True)
        self.app.run()
        self.state["active"] = False
        self.state["running"] = False
        try:
            self._hotkey_listener.stop()
        except Exception:
            pass
        self._click_thread.join(timeout=1.5)


if __name__ == "__main__":
    AutoClickerApp().run()
