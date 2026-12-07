"""Low-level Windows SendInput keyboard helper using hardware scan codes.

Roblox ignores synthetic virtual-key events from libraries like pyautogui,
so sending DirectInput-compatible hardware scan codes via user32.SendInput
ensures reliable, low-latency A/D (or arrow) keypresses.
"""

import ctypes
import time

# Windows SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

# Hardware scan codes (US keyboard layout)
SCAN_CODES = {
    "a": (0x1E, False),
    "d": (0x20, False),
    "left": (0x4B, True),
    "right": (0x4D, True),
}

ULONG_PTR = ctypes.POINTER(ctypes.c_ulong)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_short),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", _INPUT_UNION),
    ]


_send_input = ctypes.windll.user32.SendInput
_extra = ctypes.c_ulong(0)


def _send_scancode(scan_code: int, is_extended: bool, key_up: bool) -> None:
    flags = KEYEVENTF_SCANCODE
    if is_extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP

    ki = KEYBDINPUT(0, scan_code, flags, 0, ctypes.pointer(_extra))
    inp = INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=ki))
    _send_input(1, ctypes.byref(inp), ctypes.sizeof(inp))


def press_key(key_name: str, hold_sec: float = 0.015) -> None:
    """Press and release a supported key ('a', 'd', 'left', 'right')."""
    key = key_name.lower()
    if key not in SCAN_CODES:
        raise ValueError(f"Unsupported key '{key_name}'. Supported: {list(SCAN_CODES)}")

    scan_code, is_extended = SCAN_CODES[key]
    _send_scancode(scan_code, is_extended, key_up=False)
    if hold_sec > 0:
        time.sleep(hold_sec)
    _send_scancode(scan_code, is_extended, key_up=True)


def set_dpi_aware() -> None:
    """Make process DPI-aware so mss capture pixels match SetCursorPos coordinates."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def is_roblox_focused() -> bool:
    """Return True if the currently focused Windows foreground window is Roblox."""
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if not hwnd:
        return False
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, 256)
    return "roblox" in buf.value.lower()


def click_at(x: int, y: int, hold_sec: float = 0.07) -> None:
    """Move cursor to (x, y) in screen pixels, wiggle for Roblox hover, and left-click."""
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)

    # Roblox GUI buttons require a real MOUSEEVENTF_MOVE delta to update hover state
    wiggle_r = INPUT(INPUT_MOUSE, _INPUT_UNION(mi=MOUSEINPUT(2, 0, 0, MOUSEEVENTF_MOVE, 0, ctypes.pointer(_extra))))
    wiggle_l = INPUT(INPUT_MOUSE, _INPUT_UNION(mi=MOUSEINPUT(-2, 0, 0, MOUSEEVENTF_MOVE, 0, ctypes.pointer(_extra))))
    _send_input(1, ctypes.byref(wiggle_r), ctypes.sizeof(wiggle_r))
    time.sleep(0.03)
    _send_input(1, ctypes.byref(wiggle_l), ctypes.sizeof(wiggle_l))
    time.sleep(0.05)

    down = INPUT(INPUT_MOUSE, _INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, ctypes.pointer(_extra))))
    up = INPUT(INPUT_MOUSE, _INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, ctypes.pointer(_extra))))
    _send_input(1, ctypes.byref(down), ctypes.sizeof(down))
    if hold_sec > 0:
        time.sleep(hold_sec)
    _send_input(1, ctypes.byref(up), ctypes.sizeof(up))
