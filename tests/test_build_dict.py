import io
from pathlib import Path

from game_hover_dict.dictionary import DictionaryService
from scripts.build_dict import import_ecdict_csv


def test_import_ecdict_csv_populates_words_and_lemmas(tmp_path: Path):
    csv_data = (
        "word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio\n"
        'mana,"\'mɑ:nə","n. supernatural power","n. 法力值，魔力",n,,,zk,0,5000,,\n'
        'strike,straik,"v. hit forcibly","v. 打击，攻击",v,,,gk,0,800,"p:struck/d:struck/i:striking/3:strikes",\n'
    )
    db_path = tmp_path / "ecdict.db"
    count = import_ecdict_csv(io.StringIO(csv_data), db_path)
    assert count == 2

    svc = DictionaryService(db_path=db_path, user_db_path=tmp_path / "user.db")
    try:
        mana = svc.lookup("mana")
        assert mana is not None
        assert "法力" in mana.entry.translation

        struck = svc.lookup("struck")
        assert struck is not None
        assert struck.entry.word == "strike"
        assert struck.matched_from == "lemma"
    finally:
        svc.close()
