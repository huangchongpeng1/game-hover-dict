"""Application entry point for Game Hover Dictionary."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from game_hover_dict.config import load_config
from game_hover_dict.dictionary import DictionaryService
from game_hover_dict.hotkeys import Win32HotkeyManager
from game_hover_dict.ocr_engine import OcrService
from game_hover_dict.speech import SpeechService
from game_hover_dict.translator import OnlineTranslator
from game_hover_dict.ui_app import GameHoverDictApp


def get_project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Game Hover Dictionary - 英文游戏悬停取词词典")
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="启动后直接最小化到系统托盘（不弹出主查词窗口）",
    )
    args = parser.parse_args(argv)

    root_dir = get_project_root()
    data_dir = root_dir / "data"
    config_path = data_dir / "config.json"
    db_path = data_dir / "ecdict.db"
    user_db_path = data_dir / "user_data.db"
    seed_path = data_dir / "seed_dict.json"
    if not seed_path.exists() and getattr(sys, "frozen", False):
        bundled_seed = Path(getattr(sys, "_MEIPASS", root_dir)) / "data" / "seed_dict.json"
        if bundled_seed.exists():
            seed_path = bundled_seed

    config = load_config(config_path)
    dict_service = DictionaryService(db_path=db_path, user_db_path=user_db_path)
    dict_service.ensure_seeded(seed_path)
    ocr_service = OcrService(preferred_engine=config.ocr_engine)
    translator = OnlineTranslator()
    speech_service = SpeechService(mode=config.tts_mode)

    app = GameHoverDictApp(
        config=config,
        config_path=config_path,
        dict_service=dict_service,
        ocr_service=ocr_service,
        translator=translator,
        speech_service=speech_service,
    )

    hotkeys = Win32HotkeyManager()
    try:
        hotkeys.register(config.toggle_hotkey, lambda: app.root.after(0, app.toggle_hover))
        hotkeys.register(config.lookup_hotkey, lambda: app.root.after(0, app.lookup_win.toggle))
        hotkeys.start()
    except ValueError:
        pass

    try:
        app.run(show_lookup_on_start=not args.minimized)
    finally:
        hotkeys.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
