"""Cursor hover dwell state machine and background Win32 cursor poller."""

from __future__ import annotations

import ctypes
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

Rect = tuple[int, int, int, int]  # (left, top, right, bottom)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def get_cursor_pos() -> tuple[int, int]:
    """Read current virtual screen cursor coordinates via Win32 GetCursorPos."""
    pt = _POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def _point_in_rect(x: int, y: int, rect: Rect) -> bool:
    left, top, right, bottom = rect
    return left <= x <= right and top <= y <= bottom


@dataclass
class HoverStateMachine:
    """Deterministic dwell detector that fires once when cursor rests within tolerance."""

    dwell_ms: int = 400
    move_tolerance_px: int = 6
    enabled: bool = True

    def __post_init__(self) -> None:
        self._anchor_x: int | None = None
        self._anchor_y: int | None = None
        self._anchor_time_ms: float | None = None
        self._triggered_pos: tuple[int, int] | None = None

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if not enabled:
            self.reset()

    def reset(self) -> None:
        self._anchor_x = None
        self._anchor_y = None
        self._anchor_time_ms = None
        self._triggered_pos = None

    def update(
        self,
        x: int,
        y: int,
        now_ms: float,
        excluded_rects: list[Rect] | None = None,
    ) -> tuple[int, int] | None:
        """Advance state with cursor position; returns (x, y) on fresh dwell trigger."""
        if not self.enabled:
            return None

        if excluded_rects and any(_point_in_rect(x, y, r) for r in excluded_rects):
            self.reset()
            return None

        if self._anchor_x is None or self._anchor_y is None or self._anchor_time_ms is None:
            self._anchor_x = x
            self._anchor_y = y
            self._anchor_time_ms = now_ms
            self._triggered_pos = None
            return None

        dist = math.hypot(x - self._anchor_x, y - self._anchor_y)
        if dist > self.move_tolerance_px:
            self._anchor_x = x
            self._anchor_y = y
            self._anchor_time_ms = now_ms
            self._triggered_pos = None
            return None

        if self._triggered_pos is not None:
            return None

        if (now_ms - self._anchor_time_ms) >= self.dwell_ms:
            self._triggered_pos = (x, y)
            return (x, y)

        return None


class CursorPoller:
    """Lightweight background polling loop driving HoverStateMachine."""

    def __init__(
        self,
        state_machine: HoverStateMachine,
        on_trigger: Callable[[int, int], None],
        on_move_away: Callable[[int, int], None] | None = None,
        get_excluded_rects: Callable[[], list[Rect]] | None = None,
        poll_interval_s: float = 0.05,
    ) -> None:
        self._sm = state_machine
        self._on_trigger = on_trigger
        self._on_move_away = on_move_away
        self._get_excluded_rects = get_excluded_rects
        self._poll_interval_s = poll_interval_s
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_trigger: tuple[int, int] | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="HoverPoller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                x, y = get_cursor_pos()
                excluded = self._get_excluded_rects() if self._get_excluded_rects else None
                now_ms = time.monotonic() * 1000.0
                triggered = self._sm.update(x, y, now_ms=now_ms, excluded_rects=excluded)
                if triggered is not None:
                    self._last_trigger = triggered
                    self._on_trigger(*triggered)
                elif self._last_trigger is not None and self._on_move_away is not None:
                    lx, ly = self._last_trigger
                    if math.hypot(x - lx, y - ly) > max(28, self._sm.move_tolerance_px * 4):
                        if not (excluded and any(_point_in_rect(x, y, r) for r in excluded)):
                            self._last_trigger = None
                            self._on_move_away(x, y)
            except Exception:
                pass
            self._stop_event.wait(self._poll_interval_s)
