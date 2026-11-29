from pathlib import Path

import pytest

from game_hover_dict.dictionary import DictionaryService


@pytest.fixture()
def dict_service(tmp_path: Path) -> DictionaryService:
    seed_path = Path(__file__).resolve().parents[1] / "data" / "seed_dict.json"
    svc = DictionaryService(
        db_path=tmp_path / "ecdict.db",
        user_db_path=tmp_path / "user_data.db",
    )
    svc.ensure_seeded(seed_path)
    return svc


def test_exact_lookup_returns_english_and_chinese(dict_service: DictionaryService):
    res = dict_service.lookup("inventory")
    assert res is not None
    assert res.entry.word == "inventory"
    assert "items" in res.entry.definition.lower()
    assert "库存" in res.entry.translation or "背包" in res.entry.translation
    assert res.matched_from == "exact"


def test_lookup_normalizes_case_and_punctuation(dict_service: DictionaryService):
    res = dict_service.lookup('  "Quest,"  ')
    assert res is not None
    assert res.entry.word == "quest"


def test_lookup_resolves_exchange_inflections(dict_service: DictionaryService):
    went = dict_service.lookup("went")
    assert went is not None
    assert went.entry.word == "go"
    assert went.matched_from == "lemma"

    enemies = dict_service.lookup("enemies")
    assert enemies is not None
    assert enemies.entry.word == "enemy"


def test_lookup_rule_based_lemmatization(dict_service: DictionaryService):
    # Even without exchange match, suffix stripping finds base word
    running = dict_service.lookup("running")
    assert running is not None
    assert running.entry.word == "run"

    potions = dict_service.lookup("potions")
    assert potions is not None
    assert potions.entry.word == "potion"


def test_prefix_suggest(dict_service: DictionaryService):
    suggestions = dict_service.suggest("eq")
    assert "equip" in suggestions


def test_history_and_wordbook(dict_service: DictionaryService):
    dict_service.add_history("stamina")
    dict_service.add_history("shield")
    dict_service.add_history("stamina")
    history = dict_service.get_history(limit=5)
    assert history[0] == "stamina"
    assert history.count("stamina") == 1

    assert dict_service.is_in_wordbook("stamina") is False
    added = dict_service.toggle_wordbook("stamina")
    assert added is True
    assert dict_service.is_in_wordbook("stamina") is True
    assert "stamina" in dict_service.get_wordbook()
    removed = dict_service.toggle_wordbook("stamina")
    assert removed is False
    assert dict_service.is_in_wordbook("stamina") is False
