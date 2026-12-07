"""Native macOS AppKit Floating UI for Roblox Auto-Chop Bot.

Replaces Tkinter on macOS to avoid Apple CommandLineTools Tk crashes and provide
crisp native dark-mode rendering, Thai typography, and reliable always-on-top behavior.
"""

import os
from pathlib import Path
import subprocess
import threading
import AppKit
import Foundation
import objc

from bot import load_config, run_live_bot
from input_backend import check_macos_permissions, set_dpi_aware
from overlay_macos import MacGameOverlay


def _color(hex_str: str, alpha: float = 1.0) -> AppKit.NSColor:
    h = hex_str.lstrip("#")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


def _make_box(frame, bg_hex: str, border_hex: str = None, radius: float = 8.0) -> AppKit.NSView:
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
    bg_hex: str = None,
    radius: float = 0.0,
) -> AppKit.NSTextField:
    lbl = AppKit.NSTextField.alloc().initWithFrame_(frame)
    lbl.setStringValue_(text)
    lbl.setBezeled_(False)
    lbl.setEditable_(False)
    lbl.setSelectable_(False)
    lbl.setAlignment_(align)
    lbl.setTextColor_(_color(fg_hex))
    font = (
        AppKit.NSFont.boldSystemFontOfSize_(size)
        if bold
        else AppKit.NSFont.systemFontOfSize_(size)
    )
    lbl.setFont_(font)
    if bg_hex:
        lbl.setDrawsBackground_(False)
        lbl.setWantsLayer_(True)
        lbl.layer().setBackgroundColor_(_color(bg_hex).CGColor())
        if radius > 0:
            lbl.layer().setCornerRadius_(radius)
    else:
        lbl.setDrawsBackground_(False)
    return lbl


def _make_button(
    frame,
    title: str,
    target,
    action: str,
    bg_hex: str,
    fg_hex: str = "#ffffff",
    size: float = 12.0,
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


def _set_button_title(
    btn: AppKit.NSButton, title: str, fg_hex: str = "#ffffff", size: float = 12.0, bold: bool = False
) -> None:
    font = (
        AppKit.NSFont.boldSystemFontOfSize_(size)
        if bold
        else AppKit.NSFont.systemFontOfSize_(size)
    )
    pstyle = AppKit.NSMutableParagraphStyle.alloc().init()
    pstyle.setAlignment_(AppKit.NSTextAlignmentCenter)
    attrs = {
        AppKit.NSForegroundColorAttributeName: _color(fg_hex),
        AppKit.NSFontAttributeName: font,
        AppKit.NSParagraphStyleAttributeName: pstyle,
    }
    attr_title = Foundation.NSAttributedString.alloc().initWithString_attributes_(title, attrs)
    btn.setAttributedTitle_(attr_title)


class _UIController(Foundation.NSObject):
    def initWithState_(self, shared_state):
        self = objc.super(_UIController, self).init()
        if self is None:
            return None
        self.shared_state = shared_state
        self.window = None
        self.overlay = None
        self.widgets = {}
        self._last_active = None
        self._last_status = None
        return self

    def buildWindow(self):
        perms = check_macos_permissions()
        missing = []
        if not perms["accessibility"]:
            missing.append("Accessibility")
        if not perms["screen_recording"]:
            missing.append("Screen Recording")

        w = 356
        extra_h = 34 if missing else 0
        h = 656 + extra_h

        # Place in top-left of main screen
        screen = AppKit.NSScreen.mainScreen()
        sf = screen.visibleFrame() if screen else Foundation.NSMakeRect(0, 0, 1440, 900)
        x = sf.origin.x + 24
        y = sf.origin.y + sf.size.height - h - 24

        rect = Foundation.NSMakeRect(x, y, w, h)
        style = (
            AppKit.NSWindowStyleMaskTitled
            | AppKit.NSWindowStyleMaskClosable
            | AppKit.NSWindowStyleMaskMiniaturizable
        )
        win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, AppKit.NSBackingStoreBuffered, False
        )
        win.setTitle_("Roblox Chop Bot v8.4")
        win.setBackgroundColor_(_color("#0f1117"))
        win.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        win.setLevel_(AppKit.NSFloatingWindowLevel)
        win.setDelegate_(self)
        self.window = win

        content = win.contentView()
        pad = 16
        inner_w = w - pad * 2
        cur_y = h - 16

        # ── Header ──────────────────────────────────────────────
        cur_y -= 28
        content.addSubview_(
            _make_label(
                Foundation.NSMakeRect(pad, cur_y, 170, 26),
                "Roblox Chop Bot",
                fg_hex="#f4f4f5",
                size=15,
                bold=True,
            )
        )
        content.addSubview_(
            _make_label(
                Foundation.NSMakeRect(pad + 136, cur_y + 5, 36, 18),
                "v8.4",
                fg_hex="#38bdf8",
                size=10,
                bold=True,
                align=AppKit.NSTextAlignmentCenter,
                bg_hex="#1e293b",
                radius=4.0,
            )
        )
        status_lbl = _make_label(
            Foundation.NSMakeRect(w - pad - 118, cur_y + 2, 118, 22),
            "พร้อมทำงาน",
            fg_hex="#facc15",
            size=11,
            bold=True,
            align=AppKit.NSTextAlignmentCenter,
            bg_hex="#422006",
            radius=5.0,
        )
        content.addSubview_(status_lbl)
        self.widgets["status_lbl"] = status_lbl

        # ── Hero Score Cards (Round & Best) ─────────────────────
        cur_y -= 12 + 78
        card_w = (inner_w - 10) / 2
        c_round = _make_box(Foundation.NSMakeRect(pad, cur_y, card_w, 78), "#1a1d27", "#2c3142")
        c_round.addSubview_(
            _make_label(Foundation.NSMakeRect(12, 50, card_w - 24, 18), "คะแนนรอบนี้", "#9ca3af", 11)
        )
        round_lbl = _make_label(
            Foundation.NSMakeRect(12, 10, card_w - 24, 38), "0", "#f4f4f5", 28, bold=True
        )
        c_round.addSubview_(round_lbl)
        content.addSubview_(c_round)
        self.widgets["round_lbl"] = round_lbl

        c_best = _make_box(
            Foundation.NSMakeRect(pad + card_w + 10, cur_y, card_w, 78), "#1a1d27", "#2c3142"
        )
        c_best.addSubview_(
            _make_label(Foundation.NSMakeRect(12, 50, card_w - 24, 18), "สถิติสูงสุด", "#9ca3af", 11)
        )
        best_lbl = _make_label(
            Foundation.NSMakeRect(12, 10, card_w - 24, 38), "0", "#4ade80", 28, bold=True
        )
        c_best.addSubview_(best_lbl)
        content.addSubview_(c_best)
        self.widgets["best_lbl"] = best_lbl

        # ── Live Metrics + Timer Bar ────────────────────────────
        cur_y -= 10 + 74
        metrics = _make_box(Foundation.NSMakeRect(pad, cur_y, inner_w, 74), "#1a1d27", "#2c3142")
        total_lbl = _make_label(
            Foundation.NSMakeRect(12, 46, 110, 18), "สับรวม: 0", "#9ca3af", 11
        )
        rounds_lbl = _make_label(
            Foundation.NSMakeRect(125, 46, 90, 18), "รอบ: 0", "#9ca3af", 11
        )
        dt_lbl = _make_label(
            Foundation.NSMakeRect(inner_w - 82, 46, 70, 18),
            "0 ms",
            "#38bdf8",
            11,
            bold=True,
            align=AppKit.NSTextAlignmentRight,
        )
        metrics.addSubview_(total_lbl)
        metrics.addSubview_(rounds_lbl)
        metrics.addSubview_(dt_lbl)

        metrics.addSubview_(
            _make_label(Foundation.NSMakeRect(12, 24, 100, 16), "หลอดเวลา", "#9ca3af", 10)
        )
        timer_lbl = _make_label(
            Foundation.NSMakeRect(inner_w - 62, 24, 50, 16),
            "0%",
            "#f4f4f5",
            10,
            bold=True,
            align=AppKit.NSTextAlignmentRight,
        )
        metrics.addSubview_(timer_lbl)

        bar_bg = _make_box(Foundation.NSMakeRect(12, 10, inner_w - 24, 9), "#0f1117", radius=4.5)
        bar_fill = _make_box(Foundation.NSMakeRect(0, 0, 0, 9), "#22c55e", radius=4.5)
        bar_bg.addSubview_(bar_fill)
        metrics.addSubview_(bar_bg)
        content.addSubview_(metrics)

        self.widgets["total_lbl"] = total_lbl
        self.widgets["rounds_lbl"] = rounds_lbl
        self.widgets["dt_lbl"] = dt_lbl
        self.widgets["timer_lbl"] = timer_lbl
        self.widgets["bar_fill"] = bar_fill
        self.widgets["bar_max_w"] = inner_w - 24

        # ── Main Start / Pause Button ───────────────────────────
        cur_y -= 10 + 42
        toggle_btn = _make_button(
            Foundation.NSMakeRect(pad, cur_y, inner_w, 42),
            "▶  เริ่มทำงาน  [F6]",
            self,
            "onToggle:",
            "#16a34a",
            "#ffffff",
            size=13,
            bold=True,
            radius=7.0,
        )
        content.addSubview_(toggle_btn)
        self.widgets["toggle_btn"] = toggle_btn

        # ── Target Score Selector (100 / 200 / 300 / 400 / MAX) ─
        cur_y -= 10 + 48
        tgt_card = _make_box(Foundation.NSMakeRect(pad, cur_y, inner_w, 48), "#1a1d27", "#2c3142")
        tgt_card.addSubview_(
            _make_label(
                Foundation.NSMakeRect(10, 27, 160, 16),
                "เป้าหมายคะแนนต่อรอบ",
                "#9ca3af",
                10,
                bold=True,
            )
        )
        self.widgets["target_btns"] = {}
        targets = [(100, "100"), (200, "200"), (300, "300"), (400, "400"), (0, "MAX")]
        tw = (inner_w - 20 - 16) / 5.0
        for idx, (val, lbl) in enumerate(targets):
            tx = 10 + idx * (tw + 4)
            is_sel = int(self.shared_state.get("target_score", 0)) == val
            btn = _make_button(
                Foundation.NSMakeRect(tx, 5, tw, 20),
                lbl,
                self,
                "onSelectTarget:",
                "#2563eb" if is_sel else "#222634",
                "#ffffff" if is_sel else "#cbd5e1",
                size=10,
                bold=True,
                radius=4.0,
            )
            btn.setTag_(val)
            tgt_card.addSubview_(btn)
            self.widgets["target_btns"][val] = btn
        content.addSubview_(tgt_card)

        # ── Speed Control Card ──────────────────────────────────
        cur_y -= 10 + 76
        spd_card = _make_box(Foundation.NSMakeRect(pad, cur_y, inner_w, 76), "#1a1d27", "#2c3142")
        spd_card.addSubview_(
            _make_label(
                Foundation.NSMakeRect(12, 48, 120, 18), "ปรับความเร็ว", "#9ca3af", 11, bold=True
            )
        )
        spd_card.addSubview_(
            _make_label(
                Foundation.NSMakeRect(inner_w - 165, 49, 153, 16),
                "(คลิกตัวเลขเพื่อรีเซ็ต)",
                "#6b7280",
                10,
                align=AppKit.NSTextAlignmentRight,
            )
        )

        btn_w = (inner_w - 24 - 76) / 2
        spd_card.addSubview_(
            _make_button(
                Foundation.NSMakeRect(12, 12, btn_w, 28),
                "◀ ช้าลง [F9]",
                self,
                "onSlower:",
                "#222634",
                "#f4f4f5",
                size=11,
            )
        )
        offset_btn = _make_button(
            Foundation.NSMakeRect(12 + btn_w + 4, 12, 68, 28),
            "+0 ms",
            self,
            "onResetSpeed:",
            "#1a1d27",
            "#f4f4f5",
            size=12,
            bold=True,
        )
        spd_card.addSubview_(offset_btn)
        self.widgets["offset_btn"] = offset_btn

        spd_card.addSubview_(
            _make_button(
                Foundation.NSMakeRect(inner_w - 12 - btn_w, 12, btn_w, 28),
                "เร็วขึ้น [F10] ▶",
                self,
                "onFaster:",
                "#222634",
                "#f4f4f5",
                size=11,
            )
        )
        content.addSubview_(spd_card)

        # ── Options Checkboxes ──────────────────────────────────
        cur_y -= 10 + 24
        auto_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "เล่นใหม่อัตโนมัติ (Play Again)", self, "onAutoToggle:"
        )
        auto_chk.setFrame_(Foundation.NSMakeRect(pad, cur_y, 220, 22))
        auto_chk.setState_(
            AppKit.NSControlStateValueOn
            if self.shared_state.get("auto_restart", True)
            else AppKit.NSControlStateValueOff
        )
        content.addSubview_(auto_chk)
        self.widgets["auto_chk"] = auto_chk

        top_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "ลอยบนสุด", self, "onTopmostToggle:"
        )
        top_chk.setFrame_(Foundation.NSMakeRect(w - pad - 88, cur_y, 88, 22))
        top_chk.setState_(AppKit.NSControlStateValueOn)
        content.addSubview_(top_chk)
        self.widgets["top_chk"] = top_chk

        # ── Self-Learning + Event-Sync Brain Card (v7) ──────────
        cur_y -= 10 + 68
        brain_card = _make_box(Foundation.NSMakeRect(pad, cur_y, inner_w, 68), "#131826", "#2e3a59")
        learn_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "🧠 AI เทรนเอง", self, "onLearnToggle:"
        )
        learn_chk.setFrame_(Foundation.NSMakeRect(10, 42, 110, 20))
        learn_chk.setState_(
            AppKit.NSControlStateValueOn
            if self.shared_state.get("self_learn", True)
            else AppKit.NSControlStateValueOff
        )
        brain_card.addSubview_(learn_chk)
        self.widgets["learn_chk"] = learn_chk

        sync_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "⚡ Event-Sync", self, "onEventSyncToggle:"
        )
        sync_chk.setFrame_(Foundation.NSMakeRect(122, 42, 118, 20))
        sync_chk.setState_(
            AppKit.NSControlStateValueOn
            if self.shared_state.get("event_sync", True)
            else AppKit.NSControlStateValueOff
        )
        brain_card.addSubview_(sync_chk)
        self.widgets["sync_chk"] = sync_chk

        brain_card.addSubview_(
            _make_button(
                Foundation.NSMakeRect(inner_w - 76, 42, 66, 20),
                "รีเซ็ต",
                self,
                "onResetBrain:",
                "#27272a",
                "#a1a1aa",
                size=9,
                radius=4.0,
            )
        )

        brain_meta_lbl = _make_label(
            Foundation.NSMakeRect(10, 23, inner_w - 20, 16),
            "เทรนแล้ว: 0 รอบ | Base 76ms / Turbo 40ms",
            "#93c5fd",
            10,
        )
        brain_card.addSubview_(brain_meta_lbl)
        self.widgets["brain_meta_lbl"] = brain_meta_lbl

        brain_act_lbl = _make_label(
            Foundation.NSMakeRect(10, 6, inner_w - 20, 16),
            "พร้อมเรียนรู้ (v6)",
            "#9ca3af",
            9,
        )
        brain_card.addSubview_(brain_act_lbl)
        self.widgets["brain_act_lbl"] = brain_act_lbl
        content.addSubview_(brain_card)

        # ── Overlay Toggle Row (v8.2) ───────────────────────────
        cur_y -= 6 + 22
        ov_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "👁 แสดง Overlay ทับหน้าเกม (ไม่รบกวนบอท)", self, "onOverlayToggle:"
        )
        ov_chk.setFrame_(Foundation.NSMakeRect(pad, cur_y, inner_w, 20))
        ov_chk.setState_(
            AppKit.NSControlStateValueOn
            if self.shared_state.get("show_overlay", True)
            else AppKit.NSControlStateValueOff
        )
        content.addSubview_(ov_chk)
        self.widgets["ov_chk"] = ov_chk

        # ── Recording Row (v5 Training Data) ────────────────────
        cur_y -= 8 + 24
        rec_chk = AppKit.NSButton.checkboxWithTitle_target_action_(
            "บันทึก Log & ภาพ", self, "onRecordToggle:"
        )
        rec_chk.setFrame_(Foundation.NSMakeRect(pad, cur_y, 200, 22))
        rec_chk.setState_(
            AppKit.NSControlStateValueOn
            if self.shared_state.get("recording", True)
            else AppKit.NSControlStateValueOff
        )
        content.addSubview_(rec_chk)
        self.widgets["rec_chk"] = rec_chk

        content.addSubview_(
            _make_button(
                Foundation.NSMakeRect(w - pad - 116, cur_y - 2, 116, 24),
                "📂 โฟลเดอร์ Log",
                self,
                "onOpenLogs:",
                "#1e293b",
                "#93c5fd",
                size=10,
                bold=True,
                radius=5.0,
            )
        )

        # ── Footer ──────────────────────────────────────────────
        cur_y -= 10 + 30
        content.addSubview_(
            _make_label(
                Foundation.NSMakeRect(pad, cur_y + 6, 230, 18),
                "สลับไปจอ Roblox แล้วกด F6 เพื่อเริ่ม",
                "#6b7280",
                10,
            )
        )
        content.addSubview_(
            _make_button(
                Foundation.NSMakeRect(w - pad - 80, cur_y, 80, 28),
                "ปิด [F8]",
                self,
                "onQuit:",
                "#7f1d1d",
                "#fecaca",
                size=11,
                bold=True,
            )
        )

        # ── macOS Permissions Warning Banner ────────────────────
        if missing:
            cur_y -= 8 + 26
            content.addSubview_(
                _make_label(
                    Foundation.NSMakeRect(pad, cur_y, inner_w, 24),
                    f"⚠ โปรดอนุญาต {', '.join(missing)} ใน System Settings",
                    fg_hex="#fcd34d",
                    size=10,
                    align=AppKit.NSTextAlignmentCenter,
                    bg_hex="#451a03",
                    radius=5.0,
                )
            )

        win.makeKeyAndOrderFront_(None)

    def onToggle_(self, _sender):
        fn = self.shared_state.get("_toggle_fn")
        if fn:
            fn()

    def onSlower_(self, _sender):
        fn = self.shared_state.get("_slower_fn")
        if fn:
            fn()

    def onFaster_(self, _sender):
        fn = self.shared_state.get("_faster_fn")
        if fn:
            fn()

    def onResetSpeed_(self, _sender):
        self.shared_state["speed_offset"] = 0.0

    def onAutoToggle_(self, sender):
        self.shared_state["auto_restart"] = sender.state() == AppKit.NSControlStateValueOn

    def onRecordToggle_(self, sender):
        self.shared_state["recording"] = sender.state() == AppKit.NSControlStateValueOn

    def onLearnToggle_(self, sender):
        self.shared_state["self_learn"] = sender.state() == AppKit.NSControlStateValueOn

    def onEventSyncToggle_(self, sender):
        self.shared_state["event_sync"] = sender.state() == AppKit.NSControlStateValueOn

    def onOverlayToggle_(self, sender):
        self.shared_state["show_overlay"] = sender.state() == AppKit.NSControlStateValueOn
        if self.overlay is not None:
            self.overlay.refresh()

    def onSelectTarget_(self, sender):
        val = int(sender.tag())
        self.shared_state["target_score"] = val
        for tval, btn in self.widgets.get("target_btns", {}).items():
            is_sel = tval == val
            btn.layer().setBackgroundColor_(_color("#2563eb" if is_sel else "#222634").CGColor())
            _set_button_title(
                btn,
                "MAX" if tval == 0 else str(tval),
                "#ffffff" if is_sel else "#cbd5e1",
                10,
                True,
            )
        if self.overlay is not None:
            self.overlay.refresh()

    def onResetBrain_(self, _sender):
        fn = self.shared_state.get("_reset_brain_fn")
        if fn:
            fn()

    def onOpenLogs_(self, _sender):
        target = self.shared_state.get("session_dir") or self.shared_state.get("recordings_root")
        path = Path(target) if target else Path(__file__).parent / "recordings"
        path.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["open", str(path)])

    def onTopmostToggle_(self, sender):
        if self.window:
            level = (
                AppKit.NSFloatingWindowLevel
                if sender.state() == AppKit.NSControlStateValueOn
                else AppKit.NSNormalWindowLevel
            )
            self.window.setLevel_(level)

    def onQuit_(self, _sender):
        fn = self.shared_state.get("_stop_fn")
        if fn:
            fn()
        else:
            self.shared_state["running"] = False
        if self.overlay is not None:
            self.overlay.close()
        AppKit.NSApp.stop_(None)
        if self.window:
            self.window.close()

    def windowWillClose_(self, _notification):
        fn = self.shared_state.get("_stop_fn")
        if fn:
            fn()
        else:
            self.shared_state["running"] = False
        if self.overlay is not None:
            self.overlay.close()
        AppKit.NSApp.stop_(None)

    def refresh_(self, _timer):
        st = self.shared_state
        if not st.get("running", True):
            AppKit.NSApp.stop_(None)
            if self.window:
                self.window.close()
            return

        status = st.get("status_text", "PAUSED")
        if status != self._last_status:
            self._last_status = status
            lbl = self.widgets["status_lbl"]
            if status == "RUNNING":
                lbl.setStringValue_("● กำลังสับ")
                lbl.layer().setBackgroundColor_(_color("#14532d").CGColor())
                lbl.setTextColor_(_color("#4ade80"))
            elif status == "PLAY AGAIN...":
                lbl.setStringValue_("↻ เริ่มรอบใหม่")
                lbl.layer().setBackgroundColor_(_color("#1e3a8a").CGColor())
                lbl.setTextColor_(_color("#93c5fd"))
            elif status.startswith("GOAL "):
                lbl.setStringValue_(f"✓ ถึงเป้า {status[5:]}")
                lbl.layer().setBackgroundColor_(_color("#14532d").CGColor())
                lbl.setTextColor_(_color("#86efac"))
            elif status == "WAIT ROBLOX":
                lbl.setStringValue_("รอหน้าจอ Roblox")
                lbl.layer().setBackgroundColor_(_color("#27272a").CGColor())
                lbl.setTextColor_(_color("#d4d4d8"))
            else:
                lbl.setStringValue_("พร้อมทำงาน")
                lbl.layer().setBackgroundColor_(_color("#422006").CGColor())
                lbl.setTextColor_(_color("#facc15"))

        active = bool(st.get("active", False))
        if active != self._last_active:
            self._last_active = active
            btn = self.widgets["toggle_btn"]
            if active:
                btn.layer().setBackgroundColor_(_color("#d97706").CGColor())
                _set_button_title(btn, "⏸  หยุดชั่วคราว  [F6]", "#ffffff", 13, True)
            else:
                btn.layer().setBackgroundColor_(_color("#16a34a").CGColor())
                _set_button_title(btn, "▶  เริ่มทำงาน  [F6]", "#ffffff", 13, True)

        self.widgets["round_lbl"].setStringValue_(f"{st.get('round_chops', 0)}")
        self.widgets["best_lbl"].setStringValue_(f"{st.get('best_chops', 0)}")
        self.widgets["total_lbl"].setStringValue_(f"สับรวม: {st.get('total_chops', 0)}")
        self.widgets["rounds_lbl"].setStringValue_(f"รอบ: {st.get('rounds', 0)}")
        self.widgets["dt_lbl"].setStringValue_(f"{st.get('last_dt_ms', 0.0):.0f} ms")

        t_pct = max(0.0, min(100.0, float(st.get("timer_pct", 0.0))))
        self.widgets["timer_lbl"].setStringValue_(f"{t_pct:.0f}%")
        fill = self.widgets["bar_fill"]
        fill_w = self.widgets["bar_max_w"] * (t_pct / 100.0)
        fill.setFrame_(Foundation.NSMakeRect(0, 0, fill_w, 9))
        bar_hex = "#22c55e" if t_pct > 50.0 else ("#f59e0b" if t_pct > 25.0 else "#ef4444")
        fill.layer().setBackgroundColor_(_color(bar_hex).CGColor())

        off_ms = int(round(float(st.get("speed_offset", 0.0)) * 1000))
        _set_button_title(self.widgets["offset_btn"], f"{off_ms:+d} ms", "#f4f4f5", 12, True)

        bs = st.get("brain_stats") or {}
        if "brain_meta_lbl" in self.widgets:
            cur_tree = str(st.get("current_tree", "พร้อมตรวจจับต้นไม้"))
            self.widgets["brain_meta_lbl"].setStringValue_(f"🌲 {cur_tree}")
            act = str(bs.get("last_action", "พร้อมเรียนรู้ (v8 Per-Tree)"))
            if len(act) > 48:
                act = act[:45] + "..."
            self.widgets["brain_act_lbl"].setStringValue_(
                f"เทรน {bs.get('rounds_trained', 0)} รอบ | {act}"
            )

    def refreshOverlay_(self, _timer):
        if self.overlay is not None and self.shared_state.get("running", True):
            self.overlay.refresh()


class ChopBotMacUI:
    def __init__(self) -> None:
        set_dpi_aware()
        self.config = load_config()
        self.shared_state: dict = {
            "active": False,
            "running": True,
            "speed_offset": 0.0,
            "auto_restart": bool(self.config.get("auto_restart", {}).get("enabled", True)),
            "recording": bool(self.config.get("logging", {}).get("enabled", True)),
            "self_learn": True,
            "event_sync": bool(self.config.get("detection", {}).get("event_sync", False)),
            "target_score": 0,
            "show_overlay": True,
            "overlay_data": {},
            "brain_stats": {},
            "status_text": "PAUSED",
            "round_chops": 0,
            "best_chops": 0,
            "total_chops": 0,
            "rounds": 0,
            "timer_pct": 0.0,
            "last_dt_ms": 0.0,
        }

        self.app = AppKit.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)

        self.controller = _UIController.alloc().initWithState_(self.shared_state)
        self.controller.buildWindow()
        self.overlay = MacGameOverlay(self.config, self.shared_state)
        self.controller.overlay = self.overlay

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

        self.timer = Foundation.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self.controller, "refresh:", None, True
        )
        self.overlay_timer = Foundation.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.05, self.controller, "refreshOverlay:", None, True
        )

    def run(self) -> None:
        self.app.activateIgnoringOtherApps_(True)
        self.app.run()
        self.shared_state["running"] = False
        self.bot_thread.join(timeout=2.0)


if __name__ == "__main__":
    ChopBotMacUI().run()
