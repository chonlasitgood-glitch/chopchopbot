"""Low-level macOS Quartz/AppKit input & window helper.

Uses CoreGraphics CGEvent (kCGHIDEventTap) so Roblox on macOS receives
reliable hardware-level A/D (or arrow) keypresses and mouse clicks, and
AppKit NSWorkspace to check whether Roblox is the frontmost application.
"""

import time

import Quartz
from AppKit import NSWorkspace

# macOS virtual key codes (Carbon Events.h / US ANSI layout)
KEY_CODES = {
    "a": 0x00,
    "d": 0x02,
    "left": 0x7B,
    "right": 0x7C,
}


def press_key(key_name: str, hold_sec: float = 0.015) -> None:
    """Press and release a supported key ('a', 'd', 'left', 'right')."""
    key = key_name.lower()
    if key not in KEY_CODES:
        raise ValueError(f"Unsupported key '{key_name}'. Supported: {list(KEY_CODES)}")

    keycode = KEY_CODES[key]
    down = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
    Quartz.CGEventSetFlags(down, 0)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)

    if hold_sec > 0:
        time.sleep(hold_sec)

    up = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
    Quartz.CGEventSetFlags(up, 0)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def set_dpi_aware() -> None:
    """No-op on macOS (Quartz and mss monitor bounds both use logical points)."""
    pass


def is_roblox_focused() -> bool:
    """Return True if the frontmost macOS application is Roblox."""
    try:
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return False
        name = (app.localizedName() or "").lower()
        bundle = (app.bundleIdentifier() or "").lower()
        return "roblox" in name or "roblox" in bundle
    except Exception:
        return False


def _post_mouse(event_type: int, x: float, y: float) -> None:
    ev = Quartz.CGEventCreateMouseEvent(
        None, event_type, (float(x), float(y)), Quartz.kCGMouseButtonLeft
    )
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def click_at(x: int, y: int, hold_sec: float = 0.07) -> None:
    """Move cursor to (x, y) in logical screen points, wiggle for Roblox hover, and left-click."""
    fx, fy = float(x), float(y)
    _post_mouse(Quartz.kCGEventMouseMoved, fx, fy)
    time.sleep(0.05)

    # Small wiggle so Roblox GUI buttons register hover state
    _post_mouse(Quartz.kCGEventMouseMoved, fx + 2.0, fy)
    time.sleep(0.03)
    _post_mouse(Quartz.kCGEventMouseMoved, fx, fy)
    time.sleep(0.05)

    _post_mouse(Quartz.kCGEventLeftMouseDown, fx, fy)
    if hold_sec > 0:
        time.sleep(hold_sec)
    _post_mouse(Quartz.kCGEventLeftMouseUp, fx, fy)


def check_macos_permissions() -> dict:
    """Check macOS Accessibility and Screen Recording permissions."""
    perms = {"accessibility": True, "screen_recording": True}
    try:
        import ctypes

        app_services = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        perms["accessibility"] = bool(app_services.AXIsProcessTrusted())
    except Exception:
        pass

    try:
        if hasattr(Quartz, "CGPreflightScreenCaptureAccess"):
            perms["screen_recording"] = bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        pass

    return perms
