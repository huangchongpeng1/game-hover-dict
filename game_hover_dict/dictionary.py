"""Offline SQLite English-Chinese / English-English dictionary service."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

_EDGE_PUNCT_RE = re.compile(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$")


@dataclass(frozen=True)
class DictEntry:
    """Single dictionary entry."""

    word: str
    phonetic: str = ""
    definition: str = ""
    translation: str = ""
    pos: str = ""
    tag: str = ""
    exchange: str = ""


@dataclass(frozen=True)
class LookupResult:
    """Dictionary lookup result with resolution metadata."""

    entry: DictEntry
    matched_from: str  # "exact" | "lemma"


def normalize_query(raw: str) -> str:
    """Normalize raw token/input by stripping surrounding whitespace and punctuation."""
    cleaned = raw.strip()
    cleaned = _EDGE_PUNCT_RE.sub("", cleaned)
    if cleaned.lower().endswith("'s") and len(cleaned) > 2:
        cleaned = cleaned[:-2]
    return cleaned.strip()


def parse_exchange_inflections(base_word: str, exchange: str) -> list[str]:
    """Extract inflected word forms from ECDICT exchange string."""
    if not exchange:
        return []
    forms: list[str] = []
    for part in exchange.split("/"):
        if ":" not in part:
            continue
        code, val = part.split(":", 1)
        val = val.strip()
        if not val or code in {"0", "1"}:
            continue
        if val.lower() != base_word.lower():
            forms.append(val.lower())
    return forms


def _candidate_lemmas(word: str) -> list[str]:
    """Generate rule-based base form candidates for English inflections."""
    w = word.lower()
    candidates: list[str] = []

    def add(c: str) -> None:
        if c and c != w and c not in candidates:
            candidates.append(c)

    if w.endswith("ies") and len(w) > 4:
        add(w[:-3] + "y")
    if w.endswith("es") and len(w) > 3:
        add(w[:-2])
        add(w[:-1])
    if w.endswith("s") and len(w) > 2 and not w.endswith("ss"):
        add(w[:-1])

    if w.endswith("ied") and len(w) > 4:
        add(w[:-3] + "y")
    if w.endswith("ed") and len(w) > 3:
        stem = w[:-2]
        add(stem)
        add(stem + "e")
        if len(stem) >= 2 and stem[-1] == stem[-2]:
            add(stem[:-1])

    if w.endswith("ing") and len(w) > 4:
        stem = w[:-3]
        add(stem)
        add(stem + "e")
        if len(stem) >= 2 and stem[-1] == stem[-2]:
            add(stem[:-1])

    if w.endswith("ier") and len(w) > 4:
        add(w[:-3] + "y")
    if w.endswith("er") and len(w) > 3:
        add(w[:-2])
        add(w[:-1])

    if w.endswith("iest") and len(w) > 5:
        add(w[:-4] + "y")
    if w.endswith("est") and len(w) > 4:
        add(w[:-3])
        add(w[:-2])

    return candidates


class DictionaryService:
    """Thread-safe offline SQLite dictionary, history, and wordbook service."""

    def __init__(self, db_path: Path, user_db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.user_db_path = Path(user_db_path)
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.user_db_path.parent.mkdir(parents=True, exist_ok=True)

        self._dict_conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._dict_conn.row_factory = sqlite3.Row
        self._user_conn = sqlite3.connect(self.user_db_path, check_same_thread=False)
        self._user_conn.row_factory = sqlite3.Row
        self._init_schemas()

    def _init_schemas(self) -> None:
        with self._lock:
            self._dict_conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stardict (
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
                CREATE INDEX IF NOT EXISTS idx_stardict_sw ON stardict(sw);
                CREATE TABLE IF NOT EXISTS lemmas (
                    inflected TEXT PRIMARY KEY COLLATE NOCASE,
                    base_word TEXT NOT NULL
                );
                """
            )
            self._dict_conn.commit()

            self._user_conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS history (
                    word TEXT PRIMARY KEY COLLATE NOCASE,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS wordbook (
                    word TEXT PRIMARY KEY COLLATE NOCASE,
                    added_at REAL NOT NULL
                );
                """
            )
            self._user_conn.commit()

    def close(self) -> None:
        """Close SQLite connections."""
        with self._lock:
            self._dict_conn.close()
            self._user_conn.close()

    def entry_count(self) -> int:
        """Return total number of entries in dictionary."""
        with self._lock:
            row = self._dict_conn.execute("SELECT COUNT(*) FROM stardict").fetchone()
            return int(row[0]) if row else 0

    def ensure_seeded(self, seed_json_path: Path) -> int:
        """Populate starter entries if dictionary DB is currently empty."""
        with self._lock:
            if self.entry_count() > 0 or not seed_json_path.exists():
                return self.entry_count()

            records = json.loads(seed_json_path.read_text(encoding="utf-8"))
            lemma_rows: list[tuple[str, str]] = []
            dict_rows: list[tuple[str, str, str, str, str, str, str, str, int]] = []
            for item in records:
                word = item["word"].strip()
                sw = re.sub(r"[^a-z0-9]", "", word.lower())
                exchange = item.get("exchange", "")
                dict_rows.append(
                    (
                        word,
                        sw,
                        item.get("phonetic", ""),
                        item.get("definition", ""),
                        item.get("translation", ""),
                        item.get("pos", ""),
                        item.get("tag", ""),
                        exchange,
                        int(item.get("frq", 0)),
                    )
                )
                for form in parse_exchange_inflections(word, exchange):
                    lemma_rows.append((form, word))

            self._dict_conn.executemany(
                """
                INSERT OR IGNORE INTO stardict
                (word, sw, phonetic, definition, translation, pos, tag, exchange, frq)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                dict_rows,
            )
            if lemma_rows:
                self._dict_conn.executemany(
                    "INSERT OR IGNORE INTO lemmas (inflected, base_word) VALUES (?, ?)",
                    lemma_rows,
                )
            self._dict_conn.commit()
            return self.entry_count()

    def _fetch_exact(self, word: str) -> DictEntry | None:
        row = self._dict_conn.execute(
            """
            SELECT word, phonetic, definition, translation, pos, tag, exchange
            FROM stardict
            WHERE word = ? COLLATE NOCASE
            LIMIT 1
            """,
            (word,),
        ).fetchone()
        if row is None:
            return None
        return DictEntry(
            word=row["word"],
            phonetic=row["phonetic"] or "",
            definition=row["definition"] or "",
            translation=row["translation"] or "",
            pos=row["pos"] or "",
            tag=row["tag"] or "",
            exchange=row["exchange"] or "",
        )

    def lookup(self, query: str) -> LookupResult | None:
        """Look up exact word, ECDICT inflection lemma, or rule-based stem."""
        cleaned = normalize_query(query)
        if not cleaned:
            return None

        with self._lock:
            exact = self._fetch_exact(cleaned)
            if exact is not None:
                return LookupResult(entry=exact, matched_from="exact")

            # Check ECDICT exchange lemma table
            lemma_row = self._dict_conn.execute(
                "SELECT base_word FROM lemmas WHERE inflected = ? COLLATE NOCASE LIMIT 1",
                (cleaned,),
            ).fetchone()
            if lemma_row is not None:
                base_entry = self._fetch_exact(lemma_row["base_word"])
                if base_entry is not None:
                    return LookupResult(entry=base_entry, matched_from="lemma")

            # Check ECDICT `0:<base>` convention if entry itself is an inflection stub
            for candidate in _candidate_lemmas(cleaned):
                cand_entry = self._fetch_exact(candidate)
                if cand_entry is not None:
                    return LookupResult(entry=cand_entry, matched_from="lemma")

        return None

    def suggest(self, prefix: str, limit: int = 12) -> list[str]:
        """Return prefix-matched word suggestions."""
        cleaned = normalize_query(prefix).lower()
        if not cleaned:
            return []
        sw_prefix = re.sub(r"[^a-z0-9]", "", cleaned)
        with self._lock:
            rows = self._dict_conn.execute(
                """
                SELECT word FROM stardict
                WHERE word LIKE ? COLLATE NOCASE OR sw LIKE ?
                ORDER BY
                    CASE WHEN word LIKE ? COLLATE NOCASE THEN 0 ELSE 1 END,
                    CASE WHEN frq > 0 THEN frq ELSE 9999999 END,
                    LENGTH(word),
                    word
                LIMIT ?
                """,
                (f"{cleaned}%", f"{sw_prefix}%", f"{cleaned}%", limit),
            ).fetchall()
        return [str(r["word"]) for r in rows]

    def add_history(self, word: str) -> None:
        """Record or bump a looked-up word in history."""
        cleaned = normalize_query(word)
        if not cleaned:
            return
        with self._lock:
            self._user_conn.execute(
                """
                INSERT INTO history (word, updated_at) VALUES (?, ?)
                ON CONFLICT(word) DO UPDATE SET updated_at = excluded.updated_at
                """,
                (cleaned, time.time()),
            )
            self._user_conn.commit()

    def get_history(self, limit: int = 30) -> list[str]:
        """Return most recent looked-up words."""
        with self._lock:
            rows = self._user_conn.execute(
                "SELECT word FROM history ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [str(r["word"]) for r in rows]

    def is_in_wordbook(self, word: str) -> bool:
        """Check whether a word is saved in the user's wordbook."""
        cleaned = normalize_query(word)
        if not cleaned:
            return False
        with self._lock:
            row = self._user_conn.execute(
                "SELECT 1 FROM wordbook WHERE word = ? COLLATE NOCASE LIMIT 1",
                (cleaned,),
            ).fetchone()
        return row is not None

    def toggle_wordbook(self, word: str) -> bool:
        """Add or remove word from wordbook; returns True if now present."""
        cleaned = normalize_query(word)
        if not cleaned:
            return False
        with self._lock:
            if self.is_in_wordbook(cleaned):
                self._user_conn.execute(
                    "DELETE FROM wordbook WHERE word = ? COLLATE NOCASE",
                    (cleaned,),
                )
                self._user_conn.commit()
                return False
            self._user_conn.execute(
                "INSERT INTO wordbook (word, added_at) VALUES (?, ?)",
                (cleaned, time.time()),
            )
            self._user_conn.commit()
            return True

    def get_wordbook(self, limit: int = 200) -> list[str]:
        """Return saved wordbook words newest first."""
        with self._lock:
            rows = self._user_conn.execute(
                "SELECT word FROM wordbook ORDER BY added_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [str(r["word"]) for r in rows]
