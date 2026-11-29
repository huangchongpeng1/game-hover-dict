from pathlib import Path

from game_hover_dict.speech import SpeechService


class _FakeBackend:
    def __init__(self, name: str, should_succeed: bool = True) -> None:
        self.name = name
        self.should_succeed = should_succeed
        self.calls: list[str] = []
        self.stopped = 0

    def speak(self, text: str) -> bool:
        self.calls.append(text)
        return self.should_succeed

    def stop(self) -> None:
        self.stopped += 1


def test_empty_text_is_ignored():
    offline = _FakeBackend("offline")
    online = _FakeBackend("online")
    svc = SpeechService(mode="auto", offline_backend=offline, online_backend=online)
    assert svc.speak_sync("   ") is False
    assert offline.calls == []
    assert online.calls == []


def test_auto_mode_uses_online_then_falls_back_to_offline():
    offline = _FakeBackend("offline", should_succeed=True)
    online = _FakeBackend("online", should_succeed=False)
    svc = SpeechService(mode="auto", offline_backend=offline, online_backend=online)

    ok = svc.speak_sync("Enchantment")
    assert ok is True
    assert online.calls == ["Enchantment"]
    assert offline.calls == ["Enchantment"]


def test_offline_mode_skips_online_backend():
    offline = _FakeBackend("offline", should_succeed=True)
    online = _FakeBackend("online", should_succeed=True)
    svc = SpeechService(mode="offline", offline_backend=offline, online_backend=online)

    ok = svc.speak_sync("Stamina")
    assert ok is True
    assert online.calls == []
    assert offline.calls == ["Stamina"]


def test_windows_sapi_backend_initializes_cleanly(tmp_path: Path):
    from game_hover_dict.speech import WindowsSapiBackend

    backend = WindowsSapiBackend()
    assert backend.name == "offline"
    backend.stop()
