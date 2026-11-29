from pathlib import Path

from game_hover_dict.config import AppConfig
from game_hover_dict.dictionary import DictionaryService
from game_hover_dict.ocr_engine import OcrService
from game_hover_dict.translator import OnlineTranslator
from game_hover_dict.ui_app import GameHoverDictApp


def test_app_ui_smoke(tmp_path: Path):
    seed_path = Path(__file__).resolve().parents[1] / "data" / "seed_dict.json"
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig()
    dict_svc = DictionaryService(tmp_path / "ecdict.db", tmp_path / "user.db")
    dict_svc.ensure_seeded(seed_path)
    ocr_svc = OcrService(preferred_engine="winrt")
    translator = OnlineTranslator()

    app = GameHoverDictApp(cfg, cfg_path, dict_svc, ocr_svc, translator)
    try:
        app.lookup_win.perform_lookup("quest")
        assert app.lookup_win.res_word_lbl.cget("text") == "quest"

        res = dict_svc.lookup("inventory")
        app.popup.show_lookup(100, 100, "inventory", res, "Open inventory", False)
        app.root.update()
        assert app.popup.get_rect() is not None
        import ctypes
        assert ctypes.windll.user32.IsWindowVisible(app.popup._hwnd) == 1
        app.popup.hide()
        assert app.popup.get_rect() is None
    finally:
        ocr_svc.close()
        dict_svc.close()
        app.root.destroy()
