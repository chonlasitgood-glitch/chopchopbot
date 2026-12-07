"""Cross-platform input & global hotkey abstraction (Windows + macOS)."""

import sys
from typing import Callable, Dict

IS_MACOS = sys.platform == "darwin"
IS_WINDOWS = sys.platform == "win32"

if IS_MACOS:
    from input_macos import (
        check_macos_permissions,
        click_at,
        is_roblox_focused,
        press_key,
        set_dpi_aware,
    )
elif IS_WINDOWS:
    from input_win32 import (
        click_at,
        is_roblox_focused,
        press_key,
        set_dpi_aware,
    )

    def check_macos_permissions() -> dict:
        return {"accessibility": True, "screen_recording": True}
else:
    raise RuntimeError(f"Unsupported platform: {sys.platform}")


class HotkeyManager:
    """Cross-platform global hotkey manager.

    - Windows: uses `keyboard` (original behavior).
    - macOS: uses `pynput.keyboard.Listener` (no sudo required; uses Accessibility/Input Monitoring).
    """

    def __init__(self) -> None:
        self._callbacks: Dict[str, Callable[[], None]] = {}
        self._listener = None
        self._pressed: set = set()

    def register(self, key_name: str, callback: Callable[[], None]) -> None:
        self._callbacks[key_name.strip().lower()] = callback

    def start(self) -> None:
        if IS_WINDOWS:
            import keyboard

            for key_name, cb in self._callbacks.items():
                keyboard.add_hotkey(key_name, cb)
            return

        if IS_MACOS:
            from pynput import keyboard as pynput_kb

            def _normalize(k) -> str:
                if isinstance(k, pynput_kb.Key):
                    return k.name.lower()
                if isinstance(k, pynput_kb.KeyCode) and k.char:
                    return k.char.lower()
                return ""

            def on_press(k) -> None:
                name = _normalize(k)
                if not name or name in self._pressed:
                    return
                self._pressed.add(name)
                cb = self._callbacks.get(name)
                if cb is not None:
                    try:
                        cb()
                    except Exception as exc:
                        print(f"[HOTKEY] Callback error for {name}: {exc}")

            def on_release(k) -> None:
                name = _normalize(k)
                self._pressed.discard(name)

            self._listener = pynput_kb.Listener(on_press=on_press, on_release=on_release)
            self._listener.daemon = True
            self._listener.start()

    def stop(self) -> None:
        if IS_WINDOWS:
            try:
                import keyboard

                keyboard.unhook_all()
            except Exception:
                pass
            return

        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
            self._pressed.clear()
