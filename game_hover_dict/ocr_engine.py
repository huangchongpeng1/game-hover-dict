"""Screen capture around cursor and local OCR engine (RapidOCR + Windows WinRT OCR)."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageGrab, ImageOps

_WORD_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'-]*[A-Za-z]|[A-Za-z]")


@dataclass(frozen=True)
class OcrWord:
    """Recognized word/token with bounding box (left, top, right, bottom) in crop pixels."""

    text: str
    bbox: tuple[int, int, int, int]


@dataclass(frozen=True)
class OcrResult:
    """Result of OCR around cursor."""

    word: str | None
    context_line: str
    words: list[OcrWord]
    engine_used: str


class OcrBackend(Protocol):
    name: str

    def recognize(self, image: Image.Image) -> list[OcrWord]:
        ...

    def close(self) -> None:
        ...


def _split_tokens_with_boxes(text: str, bbox: tuple[int, int, int, int]) -> list[OcrWord]:
    """Split multi-word OCR output into approximate per-word bounding boxes."""
    stripped = text.strip()
    if not stripped:
        return []
    if " " not in stripped and "\t" not in stripped:
        return [OcrWord(stripped, bbox)]

    x0, y0, x1, y1 = bbox
    width = max(1, x1 - x0)
    total_len = max(1, len(stripped))
    out: list[OcrWord] = []
    for match in re.finditer(r"\S+", stripped):
        tok = match.group(0)
        start, end = match.span()
        wx0 = x0 + int(width * (start / total_len))
        wx1 = x0 + int(width * (end / total_len))
        out.append(OcrWord(tok, (wx0, y0, max(wx0 + 1, wx1), y1)))
    return out


def extract_english_token(raw: str) -> str | None:
    """Extract clean English word token from OCR token, ignoring numbers/noise."""
    match = _WORD_TOKEN_RE.search(raw)
    if not match:
        return None
    token = match.group(0).strip("-'")
    if len(token) < 2 and token.lower() not in {"a", "i"}:
        return None
    return token


def _merge_fragments(words: list[OcrWord], gap_threshold: float = 6.0) -> list[OcrWord]:
    """Merge adjacent OCR fragments on the same line into full words.

    The zh-Hans-CN WinRT OCR engine often splits English words into sub-token
    fragments (e.g. "Sword" -> "SWO" + "rd").  This function detects fragments
    on the same horizontal line whose bounding boxes are very close together
    (gap < 6px — essentially touching) and whose concatenation looks like a
    plausible English token, and merges them.  It only merges when at least one
    of the adjacent pieces is a short fragment (<=3 chars) that is unlikely to
    be a standalone English word.
    """
    if len(words) <= 1:
        return list(words)

    # Group words by approximate line (vertical center within half-height tolerance)
    lines: list[list[OcrWord]] = []
    for w in sorted(words, key=lambda w: (w.bbox[1], w.bbox[0])):
        placed = False
        cy = (w.bbox[1] + w.bbox[3]) / 2.0
        h = max(8.0, float(w.bbox[3] - w.bbox[1]))
        for line in lines:
            ref = line[0]
            ref_cy = (ref.bbox[1] + ref.bbox[3]) / 2.0
            ref_h = max(8.0, float(ref.bbox[3] - ref.bbox[1]))
            if abs(cy - ref_cy) <= max(h, ref_h) * 0.6:
                line.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])

    # Short standalone words that should NOT be merged into neighbours
    _STANDALONE_SHORT = {"a", "i", "an", "am", "as", "at", "be", "by", "do",
                         "go", "he", "if", "in", "is", "it", "me", "my", "no",
                         "of", "on", "or", "so", "to", "up", "us", "we", "hp",
                         "mp", "xp", "ok"}

    def _is_fragment(text: str) -> bool:
        """Return True if the text looks like a split fragment, not a real word."""
        clean = re.sub(r'[^A-Za-z]', '', text)
        if not clean:
            return False
        if len(clean) <= 3 and clean.lower() not in _STANDALONE_SHORT:
            return True
        return False

    merged: list[OcrWord] = []
    for line in lines:
        line.sort(key=lambda w: w.bbox[0])
        i = 0
        while i < len(line):
            current = line[i]
            cur_text = current.text
            cur_bbox = current.bbox
            j = i + 1
            did_merge = False
            while j < len(line):
                nxt = line[j]
                gap = nxt.bbox[0] - cur_bbox[2]
                if gap > gap_threshold:
                    break
                # Only merge if at least one side is a fragment
                if not (_is_fragment(cur_text) or _is_fragment(nxt.text)):
                    break
                # Both sides must be pure letters
                if not (re.fullmatch(r'[A-Za-z]+', re.sub(r'[^A-Za-z]', '', cur_text))
                        and re.fullmatch(r'[A-Za-z]+', re.sub(r'[^A-Za-z]', '', nxt.text))):
                    break
                cur_text = re.sub(r'[^A-Za-z]', '', cur_text) + re.sub(r'[^A-Za-z]', '', nxt.text)
                cur_bbox = (
                    cur_bbox[0],
                    min(cur_bbox[1], nxt.bbox[1]),
                    nxt.bbox[2],
                    max(cur_bbox[3], nxt.bbox[3]),
                )
                j += 1
                did_merge = True

            if did_merge:
                merged.append(OcrWord(cur_text, cur_bbox))
                # Also keep originals so position-based matching still works
                for k in range(i, j):
                    merged.append(line[k])
            else:
                merged.append(current)
            i = j

    return merged


def pick_word_near_point(
    words: list[OcrWord],
    target_x: int,
    target_y: int,
    max_distance_px: float = 52.0,
) -> tuple[str | None, str]:
    """Pick the English word closest to (target_x, target_y) and its same-line context."""
    # First, merge adjacent short fragments on the same line that form valid words
    # (the zh-Hans-CN OCR engine often splits English words like "Sword" -> "SWO"+"rd")
    merged_words = _merge_fragments(words)

    valid_items: list[tuple[OcrWord, str]] = []
    for item in merged_words:
        token = extract_english_token(item.text)
        if token is not None:
            valid_items.append((item, token))

    if not valid_items:
        return None, ""

    best_item: OcrWord | None = None
    best_token: str | None = None
    best_score = float("inf")

    for item, token in valid_items:
        x0, y0, x1, y1 = item.bbox
        if x0 <= target_x <= x1 and y0 <= target_y <= y1:
            best_item = item
            best_token = token
            best_score = 0.0
            break

        # Distance from point to bounding box (0 inside box, Euclidean outside)
        dx = max(x0 - target_x, 0, target_x - x1)
        dy = max(y0 - target_y, 0, target_y - y1)
        dist = math.hypot(dx, dy)
        if dist <= max_distance_px and dist < best_score:
            best_score = dist
            best_item = item
            best_token = token

    if best_item is None or best_token is None:
        return None, ""

    bx0, by0, bx1, by1 = best_item.bbox
    b_cy = (by0 + by1) / 2.0
    b_h = max(12.0, float(by1 - by0))
    line_words = [
        item
        for item in words
        if abs(((item.bbox[1] + item.bbox[3]) / 2.0) - b_cy) <= b_h * 0.8
    ]
    line_words.sort(key=lambda item: item.bbox[0])
    context_line = " ".join(w.text.strip() for w in line_words if w.text.strip())
    return best_token, context_line


class RapidOcrBackend:
    """Optional rapidocr-onnxruntime backend (recommended for game HUD fonts)."""

    name = "rapidocr"

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        self._engine = RapidOCR()

    def recognize(self, image: Image.Image) -> list[OcrWord]:
        import numpy as np  # type: ignore

        arr = np.array(image.convert("RGB"))
        result, _ = self._engine(arr)
        if not result:
            return []
        words: list[OcrWord] = []
        for entry in result:
            pts, text, _score = entry
            xs = [int(p[0]) for p in pts]
            ys = [int(p[1]) for p in pts]
            bbox = (min(xs), min(ys), max(xs), max(ys))
            words.extend(_split_tokens_with_boxes(str(text), bbox))
        return words

    def close(self) -> None:
        return None


_WINRT_PS_WORKER = r"""
$ErrorActionPreference = 'Stop'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($op, [Type]$resultType) {
    $method = $asTaskGeneric.MakeGenericMethod($resultType)
    $task = $method.Invoke($null, @($op))
    return $task.GetAwaiter().GetResult()
}

$engine = $null
foreach ($tag in @('en-US', 'en-GB', 'en')) {
    try {
        $lang = [Windows.Globalization.Language]::new($tag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
            if ($engine) { break }
        }
    } catch {}
}
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) {
    $avail = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    if ($avail.Count -gt 0) {
        $lang = [Windows.Globalization.Language]::new($avail[0].LanguageTag)
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $imgPath = $line.Trim()
    if (-not $imgPath) { continue }
    if ($imgPath -eq '__QUIT__') { break }
    try {
        if (-not $engine) {
            [Console]::Out.WriteLine('[]')
            [Console]::Out.Flush()
            continue
        }
        $bytes = [System.IO.File]::ReadAllBytes($imgPath)
        $ms = New-Object System.IO.MemoryStream(,$bytes)
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
        try {
            $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bmp = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            try {
                $res = Await-WinRT ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
                $items = @()
                foreach ($ocrLine in $res.Lines) {
                    foreach ($w in $ocrLine.Words) {
                        $r = $w.BoundingRect
                        $items += @{
                            text = $w.Text
                            x0 = [int][Math]::Floor($r.X)
                            y0 = [int][Math]::Floor($r.Y)
                            x1 = [int][Math]::Ceiling($r.X + $r.Width)
                            y1 = [int][Math]::Ceiling($r.Y + $r.Height)
                        }
                    }
                }
                if ($items.Count -eq 0) {
                    [Console]::Out.WriteLine('[]')
                } else {
                    $json = ConvertTo-Json -InputObject $items -Compress
                    [Console]::Out.WriteLine($json)
                }
            } finally {
                $bmp.Dispose()
            }
        } finally {
            $stream.Dispose()
            $ms.Dispose()
        }
    } catch {
        [Console]::Out.WriteLine('[]')
    }
    [Console]::Out.Flush()
}
"""


class WindowsWinRtOcrBackend:
    """Built-in Windows 10/11 WinRT OCR via persistent PowerShell worker."""

    name = "winrt"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._script_path = Path(tempfile.gettempdir()) / "game_hover_dict_winrt_ocr.ps1"
        self._img_path = Path(tempfile.gettempdir()) / f"game_hover_dict_ocr_{os.getpid()}.png"

    def _ensure_worker(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._script_path.write_text(_WINRT_PS_WORKER, encoding="utf-8")
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            [
                "powershell",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self._script_path),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creation_flags,
        )
        return self._proc

    def recognize(self, image: Image.Image) -> list[OcrWord]:
        with self._lock:
            image.save(self._img_path, format="PNG")
            proc = self._ensure_worker()
            if proc.stdin is None or proc.stdout is None:
                return []
            try:
                proc.stdin.write(str(self._img_path) + "\n")
                proc.stdin.flush()
                raw = proc.stdout.readline().strip()
            except (OSError, UnicodeDecodeError):
                self.close()
                return []

            if not raw:
                return []
            try:
                data = json.loads(raw)
            except ValueError:
                return []
            if isinstance(data, dict):
                data = [data]
            if not isinstance(data, list):
                return []

            words: list[OcrWord] = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                bbox = (
                    int(item.get("x0", 0)),
                    int(item.get("y0", 0)),
                    int(item.get("x1", 0)),
                    int(item.get("y1", 0)),
                )
                words.extend(_split_tokens_with_boxes(str(item.get("text", "")), bbox))
            return words

    def close(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    if self._proc.stdin and self._proc.poll() is None:
                        self._proc.stdin.write("__QUIT__\n")
                        self._proc.stdin.flush()
                    self._proc.terminate()
                except OSError:
                    pass
                self._proc = None
            try:
                if self._img_path.exists():
                    self._img_path.unlink()
            except OSError:
                pass


def capture_around_cursor(
    cursor_x: int,
    cursor_y: int,
    width: int = 320,
    height: int = 120,
) -> tuple[Image.Image, int, int]:
    """Capture screen region centered near cursor; returns (image, local_x, local_y)."""
    half_w = width // 2
    half_h = height // 2
    left = cursor_x - half_w
    top = cursor_y - half_h
    right = left + width
    bottom = top + height
    img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    return img, half_w, half_h


class OcrService:
    """Coordinates preprocessing, backend selection, and cursor-targeted word extraction."""

    def __init__(self, preferred_engine: str = "auto") -> None:
        self.preferred_engine = preferred_engine
        self._rapid_backend: RapidOcrBackend | None = None
        self._rapid_failed = False
        self._winrt_backend: WindowsWinRtOcrBackend | None = None

    def _get_backend(self) -> OcrBackend:
        if self.preferred_engine in {"auto", "rapidocr"} and not self._rapid_failed:
            if self._rapid_backend is None:
                try:
                    self._rapid_backend = RapidOcrBackend()
                except Exception:
                    self._rapid_failed = True
            if self._rapid_backend is not None:
                return self._rapid_backend

        if self._winrt_backend is None:
            self._winrt_backend = WindowsWinRtOcrBackend()
        return self._winrt_backend

    @staticmethod
    def _scale_back_words(words: list[OcrWord], scale: float) -> list[OcrWord]:
        return [
            OcrWord(
                w.text,
                (
                    int(w.bbox[0] / scale),
                    int(w.bbox[1] / scale),
                    int(w.bbox[2] / scale),
                    int(w.bbox[3] / scale),
                ),
            )
            for w in words
        ]

    def _run_with_upscale(
        self, backend: OcrBackend, image: Image.Image, scale: float = 2.5
    ) -> list[OcrWord]:
        # Try multiple preprocessing strategies to maximize recognition on game HUDs
        all_results: list[list[OcrWord]] = []

        upscaled = image.resize(
            (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
            Image.Resampling.BICUBIC,
        )

        # Strategy 1: direct upscaled color image
        words1 = backend.recognize(upscaled)
        sb1 = self._scale_back_words(words1, scale)
        if any(extract_english_token(w.text) for w in sb1):
            all_results.append(sb1)

        # Strategy 2: high-contrast grayscale (good for dark-on-light UIs)
        gray = ImageOps.autocontrast(upscaled.convert("L"), cutoff=1).convert("RGB")
        words2 = backend.recognize(gray)
        sb2 = self._scale_back_words(words2, scale)
        if any(extract_english_token(w.text) for w in sb2):
            all_results.append(sb2)

        # Strategy 3: inverted grayscale (good for light-on-dark game HUDs)
        gray_inv = ImageOps.autocontrast(
            ImageOps.invert(upscaled.convert("L")), cutoff=1
        ).convert("RGB")
        words3 = backend.recognize(gray_inv)
        sb3 = self._scale_back_words(words3, scale)
        if any(extract_english_token(w.text) for w in sb3):
            all_results.append(sb3)

        # Strategy 4: sharpen + binarize (aggressive preprocessing for unusual fonts)
        from PIL import ImageFilter
        sharpened = upscaled.convert("L").filter(ImageFilter.SHARPEN)
        threshold = 128
        binarized = sharpened.point(lambda px: 255 if px > threshold else 0, mode="L").convert("RGB")
        words4 = backend.recognize(binarized)
        sb4 = self._scale_back_words(words4, scale)
        if any(extract_english_token(w.text) for w in sb4):
            all_results.append(sb4)

        if not all_results:
            return sb1  # return whatever we got, even if no English tokens

        # Pick the result with the most recognized English tokens
        def english_count(ws: list[OcrWord]) -> int:
            return sum(1 for w in ws if extract_english_token(w.text))

        return max(all_results, key=english_count)

    def recognize_at_point(
        self,
        image: Image.Image,
        target_x: int,
        target_y: int,
    ) -> OcrResult:
        """Recognize text in crop image and return the word nearest (target_x, target_y)."""
        backend = self._get_backend()
        words = self._run_with_upscale(backend, image)
        word, line = pick_word_near_point(words, target_x, target_y)
        return OcrResult(
            word=word,
            context_line=line,
            words=words,
            engine_used=backend.name,
        )

    def recognize_screen_point(
        self,
        cursor_x: int,
        cursor_y: int,
        width: int = 320,
        height: int = 120,
    ) -> OcrResult:
        """Capture around screen cursor and recognize word under cursor."""
        img, lx, ly = capture_around_cursor(cursor_x, cursor_y, width=width, height=height)
        return self.recognize_at_point(img, lx, ly)

    def close(self) -> None:
        if self._rapid_backend is not None:
            self._rapid_backend.close()
        if self._winrt_backend is not None:
            self._winrt_backend.close()
