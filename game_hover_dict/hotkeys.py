"""Win32 RegisterHotKey manager (no global keyboard hooks)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import threading
from collections.abc import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

_MOD_MAP = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "alt": MOD_ALT,
    "win": MOD_WIN,
    "super": MOD_WIN,
}

_SPECIAL_VK = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "insert": 0x2D,
    "delete": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
}


def parse_hotkey(hotkey_str: str) -> tuple[int, int]:
    """Parse hotkey string like 'Ctrl+Shift+S' into (modifiers, virtual_key)."""
    parts = [p.strip() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"Invalid hotkey: {hotkey_str!r}")

    mods = 0
    key_token: str | None = None
    for part in parts:
        low = part.lower()
        if low in _MOD_MAP:
            mods |= _MOD_MAP[low]
        elif key_token is None:
            key_token = part
        else:
            raise ValueError(f"Multiple non-modifier keys in hotkey: {hotkey_str!r}")

    if key_token is None:
        raise ValueError(f"Missing trigger key in hotkey: {hotkey_str!r}")

    low_key = key_token.lower()
    if len(key_token) == 1 and key_token.isalnum():
        vk = ord(key_token.upper())
    elif low_key.startswith("f") and low_key[1:].isdigit():
        f_num = int(low_key[1:])
        if not 1 <= f_num <= 24:
            raise ValueError(f"Unsupported function key: {key_token!r}")
        vk = 0x70 + (f_num - 1)
    elif low_key in _SPECIAL_VK:
        vk = _SPECIAL_VK[low_key]
    else:
        raise ValueError(f"Unsupported hotkey token: {key_token!r}")

    return mods, vk


class Win32HotkeyManager:
    """Registers and dispatches global hotkeys on a dedicated Win32 message thread."""

    def __init__(self) -> None:
        self._bindings: dict[int, tuple[int, int, Callable[[], None]]] = {}
        self._next_id = 1
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._errors: list[str] = []

    def register(self, hotkey_str: str, callback: Callable[[], None]) -> int:
        """Queue a hotkey registration before calling start()."""
        mods, vk = parse_hotkey(hotkey_str)
        hid = self._next_id
        self._next_id += 1
        self._bindings[hid] = (mods, vk, callback)
        return hid

    def start(self) -> list[str]:
        """Start the message thread and register all queued hotkeys; returns any warnings."""
        if self._thread is not None and self._thread.is_alive():
            return []
        self._errors.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="Win32Hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return list(self._errors)

    def stop(self) -> None:
        """Unregister hotkeys and stop message loop."""
        if self._thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
            self._thread_id = None

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        registered_ids: list[int] = []
        for hid, (mods, vk, _) in self._bindings.items():
            ok = user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk)
            if ok:
                registered_ids.append(hid)
            else:
                self._errors.append(f"Failed to register hotkey id={hid}")
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                hid = int(msg.wParam)
                binding = self._bindings.get(hid)
                if binding is not None:
                    try:
                        binding[2]()
                    except Exception:
                        pass

        for hid in registered_ids:
            user32.UnregisterHotKey(None, hid)
