import pytest

from game_hover_dict.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse_hotkey


def test_parse_ctrl_shift_hotkey():
    mods, vk = parse_hotkey("Ctrl+Shift+S")
    assert mods == (MOD_CONTROL | MOD_SHIFT)
    assert vk == ord("S")


def test_parse_alt_function_key():
    mods, vk = parse_hotkey("Alt+F8")
    assert mods == MOD_ALT
    assert vk == 0x77


def test_parse_invalid_hotkey_raises():
    with pytest.raises(ValueError):
        parse_hotkey("Ctrl+")
