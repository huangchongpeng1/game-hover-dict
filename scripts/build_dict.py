"""Download open-source ECDICT dataset and build offline SQLite database."""

from __future__ import annotations

import csv
import io
import sqlite3
import urllib.request
import zipfile
from pathlib import Path

from game_hover_dict.dictionary import parse_exchange_inflections

ECDICT_ZIP_URL = "https://github.com/skywind3000/ECDICT/releases/download/1.0.28/ecdict-sqlite-28.zip"
ECDICT_CSV_URL = "https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv"


def import_ecdict_csv(csv_stream: io.TextIOBase, db_path: Path) -> int:
    """Import ECDICT CSV rows into stardict + lemmas tables."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        PRAGMA journal_mode = OFF;
        PRAGMA synchronous = OFF;
        CREATE TABLE stardict (
            word TEXT PRIMARY KEY COLLATE NOCASE,
            sw TEXT,
            phonetic TEXT DEFAULT '',
            definition TEXT DEFAULT '',
            translation TEXT DEFAULT '',
            pos TEXT DEFAULT '',
            tag TEXT DEFAULT '',
            exchange TEXT DEFAULT '',
            frq INTEGER DEFAULT 0
        );
        CREATE TABLE lemmas (
            inflected TEXT PRIMARY KEY COLLATE NOCASE,
            base_word TEXT NOT NULL
        );
        """
    )

    reader = csv.DictReader(csv_stream)
    dict_batch: list[tuple[str, str, str, str, str, str, str, str, int]] = []
    lemma_batch: list[tuple[str, str]] = []
    total = 0

    for row in reader:
        word = (row.get("word") or "").strip()
        if not word:
            continue
        sw = (row.get("sw") or "").strip() or "".join(ch for ch in word.lower() if ch.isalnum())
        exchange = (row.get("exchange") or "").strip()
        try:
            frq = int(row.get("frq") or 0)
        except ValueError:
            frq = 0
        dict_batch.append(
            (
                word,
                sw,
                (row.get("phonetic") or "").strip(),
                (row.get("definition") or "").strip().replace("\\n", "\n"),
                (row.get("translation") or "").strip().replace("\\n", "\n"),
                (row.get("pos") or "").strip(),
                (row.get("tag") or "").strip(),
                exchange,
                frq,
            )
        )
        for form in parse_exchange_inflections(word, exchange):
            lemma_batch.append((form, word))
        total += 1

        if len(dict_batch) >= 20000:
            conn.executemany(
                "INSERT OR IGNORE INTO stardict VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                dict_batch,
            )
            if lemma_batch:
                conn.executemany("INSERT OR IGNORE INTO lemmas VALUES (?, ?)", lemma_batch)
            dict_batch.clear()
            lemma_batch.clear()

    if dict_batch:
        conn.executemany(
            "INSERT OR IGNORE INTO stardict VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            dict_batch,
        )
    if lemma_batch:
        conn.executemany("INSERT OR IGNORE INTO lemmas VALUES (?, ?)", lemma_batch)

    conn.execute("CREATE INDEX IF NOT EXISTS idx_stardict_sw ON stardict(sw)")
    conn.commit()
    conn.close()
    return total


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    db_path = root / "data" / "ecdict.db"
    print(f"Downloading ECDICT CSV from {ECDICT_CSV_URL} ...")
    req = urllib.request.Request(ECDICT_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("utf-8", errors="replace")
    count = import_ecdict_csv(io.StringIO(text), db_path)
    print(f"Built offline dictionary at {db_path} ({count} entries).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
