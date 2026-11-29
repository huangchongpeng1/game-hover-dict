"""Configuration persistence and defaults for Game Hover Dictionary."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path


@dataclass
class AppConfig:
    """User-configurable settings for hover capture, OCR, dictionary, and UI."""

    hover_delay_ms: int = 400
    move_tolerance_px: int = 6
    capture_width: int = 480
    capture_height: int = 160
    ocr_engine: str = "auto"  # "auto" | "rapidocr" | "winrt"
    hover_enabled: bool = True
    online_translate_enabled: bool = False
    tts_mode: str = "auto"  # "auto" | "offline" | "online"
    auto_speak_on_hover: bool = False
    toggle_hotkey: str = "Ctrl+Shift+S"
    lookup_hotkey: str = "Ctrl+Shift+D"
    popup_opacity: float = 0.94
    font_size: int = 10


def load_config(path: Path) -> AppConfig:
    """Load configuration from JSON, falling back to defaults on missing/invalid files."""
    if not path.exists():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppConfig()
    except (OSError, ValueError):
        return AppConfig()

    valid_keys = {f.name for f in fields(AppConfig)}
    filtered = {k: v for k, v in raw.items() if k in valid_keys}
    defaults = asdict(AppConfig())
    defaults.update(filtered)
    return AppConfig(**defaults)


def save_config(config: AppConfig, path: Path) -> None:
    """Persist configuration atomically-ish to JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(asdict(config), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
