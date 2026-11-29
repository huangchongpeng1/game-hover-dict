from game_hover_dict.translator import OnlineTranslator


def test_empty_text_returns_error_without_network():
    translator = OnlineTranslator()
    res = translator.translate("   ")
    assert res.ok is False
    assert res.text == ""


def test_parses_successful_translation_response():
    def fake_fetch(url: str, timeout: float) -> object:
        return [[["装备传奇长剑", "Equip legendary sword", None, None, 1]], None, "en"]

    translator = OnlineTranslator(fetcher=fake_fetch)
    res = translator.translate("Equip legendary sword")
    assert res.ok is True
    assert res.text == "装备传奇长剑"


def test_network_failure_degrades_gracefully():
    def failing_fetch(url: str, timeout: float) -> object:
        raise TimeoutError("timed out")

    translator = OnlineTranslator(fetcher=failing_fetch)
    res = translator.translate("Hello world")
    assert res.ok is False
    assert "timed out" in res.error
