"""Optional on-demand online phrase/sentence translator with safe offline fallback."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TranslationResult:
    """Result from optional online translation."""

    ok: bool
    text: str = ""
    source: str = "google"
    error: str = ""


def _default_fetch_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OnlineTranslator:
    """Translates English phrases/sentences to Simplified Chinese on demand."""

    def __init__(
        self,
        timeout_s: float = 4.0,
        fetcher: Callable[[str, float], Any] | None = None,
    ) -> None:
        self.timeout_s = timeout_s
        self._fetcher = fetcher or _default_fetch_json

    def translate(self, text: str, target_lang: str = "zh-CN") -> TranslationResult:
        cleaned = " ".join(text.split())
        if not cleaned:
            return TranslationResult(ok=False, error="empty input")

        encoded = urllib.parse.quote(cleaned)
        url = (
            "https://translate.googleapis.com/translate_a/single"
            f"?client=gtx&sl=en&tl={urllib.parse.quote(target_lang)}&dt=t&q={encoded}"
        )
        try:
            payload = self._fetcher(url, self.timeout_s)
            if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
                return TranslationResult(ok=False, error="unexpected response format")
            segments = [
                str(part[0])
                for part in payload[0]
                if isinstance(part, list) and part and part[0] is not None
            ]
            translated = "".join(segments).strip()
            if not translated:
                return TranslationResult(ok=False, error="empty translation")
            return TranslationResult(ok=True, text=translated)
        except Exception as exc:
            return TranslationResult(ok=False, error=str(exc))
