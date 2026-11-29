from pathlib import Path

from game_hover_dict.config import AppConfig, load_config, save_config


def test_default_config_values():
    cfg = AppConfig()
    assert cfg.hover_delay_ms == 400
    assert cfg.move_tolerance_px == 6
    assert cfg.capture_width == 480
    assert cfg.capture_height == 160
    assert cfg.hover_enabled is True
    assert cfg.online_translate_enabled is False
    assert cfg.toggle_hotkey == "Ctrl+Shift+S"
    assert cfg.lookup_hotkey == "Ctrl+Shift+D"


def test_save_and_load_roundtrip(tmp_path: Path):
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(
        hover_delay_ms=550,
        hover_enabled=False,
        online_translate_enabled=True,
        font_size=12,
    )
    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)
    assert loaded.hover_delay_ms == 550
    assert loaded.hover_enabled is False
    assert loaded.online_translate_enabled is True
    assert loaded.font_size == 12


def test_load_corrupted_json_returns_defaults(tmp_path: Path):
    cfg_path = tmp_path / "broken.json"
    cfg_path.write_text("{not valid json", encoding="utf-8")
    loaded = load_config(cfg_path)
    assert loaded == AppConfig()
