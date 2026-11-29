# Game Hover Dictionary (`game-hover-dict`) Design Spec

Date: 2026-11-27
Target Platform: Windows 10/11 (Borderless Fullscreen & Windowed PC Games)
Location: `C:\Users\hcp\.gemini\antigravity\scratch\game-hover-dict`

## 1. Goal & Scope

Build a lightweight, non-intrusive Windows desktop utility for English PC games that:
1. Detects when the mouse hovers still (`>= 400ms` by default) over any screen region and captures a small bounding box around the cursor.
2. Runs local OCR to identify the English word directly under the cursor (plus surrounding short line context).
3. Looks up the word in a built-in offline SQLite English-Chinese + English-English dictionary (ECDICT-backed, with lemma/inflection resolution) and displays a non-activating topmost floating card near the cursor showing phonetic transcription, English definition, and Chinese translation.
4. Provides a built-in manual lookup window (searchable input with prefix autocomplete, history, wordbook/favorites, and settings), system tray menu, and global hotkeys (`Ctrl+Shift+S` toggle hover pause, `Ctrl+Shift+D` toggle manual lookup window).
5. Includes an optional, off-by-default/on-demand online phrase/sentence translator with timeout fallback.

Non-goals:
- No DLL injection, memory reading, or low-level keyboard/mouse hooks (`WH_KEYBOARD_LL` / `WH_MOUSE_LL`).
- Exclusive fullscreen (`独占全屏`) DirectX surfaces are out of scope for desktop overlays; documentation and settings clearly note Borderless Windowed / Windowed mode.

## 2. Architecture & Module Responsibilities

```
game_hover_dict/
├── __init__.py
├── main.py              # Entry point: DPI awareness, config load, dict bootstrap, app wiring
├── config.py            # JSON config dataclass, load/save, validation & defaults
├── dictionary.py        # SQLite offline dictionary (lookup, lemma resolution, prefix search, history/wordbook)
├── ocr_engine.py        # Screen crop + image preprocessing + RapidOCR / Windows WinRT OCR + word-at-cursor selection
├── translator.py        # Optional async/on-demand online phrase/sentence translator with safe fallback
├── hover_monitor.py     # Pure state machine + Win32 GetCursorPos polling loop for hover dwell detection
├── hotkeys.py           # Win32 RegisterHotKey listener thread (no global keyboard hooks)
└── ui_app.py            # Tkinter non-activating hover popup, manual lookup & settings window, system tray icon
scripts/
└── build_dict.py        # Downloads/converts open-source ECDICT CSV into offline SQLite `data/ecdict.db`
data/
├── seed_dict.json       # Embedded starter vocabulary for instant startup & deterministic offline tests
└── ecdict.db            # Generated offline SQLite dictionary (plus user history/wordbook in user_data.db)
tests/
├── test_config.py
├── test_dictionary.py
├── test_ocr_engine.py
├── test_hover_monitor.py
└── test_translator.py
```

### Module Interfaces

- **`config.py`**:
  - `AppConfig` dataclass (`hover_delay_ms=400`, `move_tolerance_px=6`, `capture_width=320`, `capture_height=120`, `ocr_engine="auto"`, `hover_enabled=True`, `online_translate_enabled=False`, `toggle_hotkey="Ctrl+Shift+S"`, `lookup_hotkey="Ctrl+Shift+D"`, `popup_opacity=0.94`, `font_size=10`).
  - `load_config(path)` / `save_config(config, path)` with graceful fallback on corrupt JSON.

- **`dictionary.py`**:
  - `DictEntry(word, phonetic, definition, translation, pos, tag, exchange, lemma)`
  - `DictionaryService(db_path, user_db_path)`:
    - `lookup(query: str) -> LookupResult | None`: normalizes punctuation/case, checks exact match, resolves inflections via `exchange` table and rule-based lemmatizer (`-s`, `-es`, `-ies`, `-ed`, `-ied`, `-ing`, `-er`, `-est`, `'s`), returns matched `DictEntry` + `matched_from`.
    - `suggest(prefix: str, limit: int = 12) -> list[str]`: prefix autocomplete ordered by word frequency (`frq`/`collins` or alphabetical).
    - `add_history(word)` / `get_history(limit=30)`
    - `toggle_wordbook(word)` / `is_in_wordbook(word)` / `get_wordbook()`
    - `ensure_seeded(seed_json_path)`: guarantees a working dictionary even before full ECDICT build.

- **`ocr_engine.py`**:
  - `OcrWord(text: str, bbox: tuple[int, int, int, int])` (pixel coordinates in cropped image).
  - `OcrResult(word: str | None, context_line: str, words: list[OcrWord], engine_used: str)`.
  - `pick_word_near_point(words: list[OcrWord], target_x: int, target_y: int) -> tuple[str | None, str]`:
    - Cleans tokens to valid English words (`[A-Za-z][A-Za-z'-]*`).
    - Prioritizes bounding boxes containing `(target_x, target_y)`; otherwise picks closest box center within max distance threshold (`<= 48px`), and joins neighboring words on the same horizontal line as `context_line`.
  - `OcrService`:
    - `RapidOcrBackend` (optional `rapidocr-onnxruntime` if installed) + `WindowsWinRtOcrBackend` (built-in `Windows.Media.Ocr` via PowerShell/WinRT bridge, zero external model needed).
    - `"auto"` tries RapidOCR first, falls back to Windows WinRT OCR.
    - Image preprocessing: 2x bicubic upscale + contrast/inversion test if first pass finds no English words (handles light text on dark game HUDs).

- **`hover_monitor.py`**:
  - `HoverStateMachine(dwell_ms=400, move_tolerance_px=6)`: pure deterministic logic with injectable clock (`now_ms`), testable without OS mouse events.
    - Tracks anchor `(x, y, moved_at_ms)` and `triggered_at: (x, y) | None`.
    - Emits `trigger` once per dwell; suppresses duplicate triggers until cursor moves beyond `move_tolerance_px`; cancels/resets immediately when disabled or cursor enters excluded popup rect.

- **`translator.py`**:
  - `OnlineTranslator(timeout_s=4.0)`: translates short phrases/sentences via Google/MyMemory public endpoint when explicitly invoked or enabled, returning `TranslationResult(text, source, error)`. Never raises on network failure.

- **`ui_app.py` & `hotkeys.py`**:
  - Calls `SetProcessDpiAwarenessContext(-4)` / `SetProcessDpiAwareness(2)` at startup.
  - Hover popup uses `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST` via `ctypes` so displaying or updating the tooltip never steals focus from a running game.
  - Manual lookup window provides live search input, suggestion list, rich entry display (phonetic, EN definition, ZH translation, lemma note), history tab, wordbook tab, and settings controls.
  - System tray (`pystray` if available, else Win32 `Shell_NotifyIconW` ctypes implementation so zero extra GUI dependencies are required) + `RegisterHotKey` global hotkeys.

## 3. Error Handling & Edge Cases

- **Missing RapidOCR or full ECDICT DB**: App starts cleanly using Windows WinRT OCR + embedded seed dictionary, and offers a one-click/script option to download full ECDICT / install `rapidocr-onnxruntime`.
- **OCR noise / non-English regions**: Non-English or empty OCR results silently ignore without flashing an empty popup.
- **Cursor over own popup**: Hover monitor skips OCR when cursor is inside the active popup or manual lookup window bounds.
- **Network unavailable**: Online translation returns a clear non-blocking status message; offline dictionary remains 100% functional.

## 4. Verification Plan

1. Unit tests (`pytest`) for `config.py`, `dictionary.py`, `ocr_engine.py` (including synthetic dark-HUD & light-HUD word images), `hover_monitor.py`, and `translator.py`.
2. Build full offline ECDICT SQLite database via `scripts/build_dict.py` and verify lookup latency and lemma coverage.
3. Smoke-test launching the desktop app (`main.py`), verifying Win32 DPI awareness, popup window creation, and manual lookup query flow.
