# Game Hover Dictionary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a lightweight Windows desktop hover-translation plugin (`game-hover-dict`) for English PC games with offline ECDICT SQLite dictionary, cursor OCR word capture, non-activating floating tooltip, manual lookup panel, global hotkeys, and optional online phrase translation.

**Architecture:** Modular Python 3.14 package (`game_hover_dict/`) separating configuration (`config.py`), SQLite dictionary + lemmatizer + history/wordbook (`dictionary.py`), screen crop + RapidOCR/WinRT OCR word selector (`ocr_engine.py`), deterministic hover dwell state machine (`hover_monitor.py`), optional online translator (`translator.py`), Win32 hotkeys (`hotkeys.py`), and non-activating `tkinter` + Win32 tray UI (`ui_app.py`).

**Tech Stack:** Python 3.14, SQLite3, `tkinter`, `ctypes` (Win32 DPI / `WS_EX_NOACTIVATE` / `RegisterHotKey` / Tray), `Pillow`, `Windows.Media.Ocr` (built-in) + optional `rapidocr-onnxruntime`, `pytest`.

---

### Task 1: Project Scaffolding & Config (`config.py`)
- Create `requirements.txt`, `game_hover_dict/__init__.py`, `tests/test_config.py`.
- Write failing tests for default config values, JSON round-trip save/load, and fallback on corrupted JSON.
- Implement `AppConfig`, `load_config`, `save_config` in `game_hover_dict/config.py`.
- Verify `pytest tests/test_config.py -v` passes.

### Task 2: Offline Dictionary Engine (`dictionary.py`) & Starter Seed (`data/seed_dict.json`)
- Write failing tests in `tests/test_dictionary.py` covering exact lookup, case/punctuation normalization, ECDICT `exchange` inflection resolution (`went -> go`, `enemies -> enemy`), rule-based suffix lemmatization (`running -> run`, `crafted -> craft`), prefix `suggest()`, search history, and wordbook favorites.
- Implement `DictionaryService` in `game_hover_dict/dictionary.py` using SQLite (`ecdict.db` + `user_data.db`).
- Verify `pytest tests/test_dictionary.py -v` passes.

### Task 3: Hover Dwell State Machine (`hover_monitor.py`)
- Write failing tests in `tests/test_hover_monitor.py` covering initial dwell trigger after `hover_delay_ms`, movement reset, duplicate suppression until cursor moves beyond tolerance, pause/disabled state, and excluded UI rectangle suppression.
- Implement `HoverStateMachine` and `CursorPoller` in `game_hover_dict/hover_monitor.py`.
- Verify `pytest tests/test_hover_monitor.py -v` passes.

### Task 4: Screen OCR & Cursor Word Selector (`ocr_engine.py`)
- Write failing tests in `tests/test_ocr_engine.py` covering `pick_word_near_point`, token sanitization (hyphens/apostrophes/punctuation), same-line context extraction, and end-to-end WinRT OCR recognition on synthetic game HUD images (both light-on-dark and dark-on-light).
- Implement `OcrWord`, `OcrResult`, `pick_word_near_point`, `RapidOcrBackend`, `WindowsWinRtOcrBackend`, and `OcrService` in `game_hover_dict/ocr_engine.py`.
- Verify `pytest tests/test_ocr_engine.py -v` passes.

### Task 5: Optional Online Translator (`translator.py`)
- Write failing tests in `tests/test_translator.py` covering successful JSON parsing with mocked transport, empty input handling, and safe non-throwing fallback on network/timeout errors.
- Implement `OnlineTranslator` and `TranslationResult` in `game_hover_dict/translator.py`.
- Verify `pytest tests/test_translator.py -v` passes.

### Task 6: Win32 Global Hotkeys (`hotkeys.py`), Non-Activating UI & Tray (`ui_app.py`), Entry Point (`main.py`)
- Implement `Win32HotkeyManager` using `RegisterHotKey` in `game_hover_dict/hotkeys.py` (with unit tests for hotkey string parsing).
- Implement `HoverPopup`, `LookupWindow`, and Win32 system tray icon in `game_hover_dict/ui_app.py`.
- Implement `main.py` and `run.bat` launcher.

### Task 7: Full ECDICT Offline Database Builder (`scripts/build_dict.py`) & Verification
- Create `scripts/build_dict.py` to download/import full ECDICT CSV into `data/ecdict.db` with indexes.
- Run `build_dict.py` to build the full offline dictionary (or verify fallback if offline), run complete `pytest` suite, and smoke-test launching the app.
