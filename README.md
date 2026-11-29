# game-hover-dict
Lightweight Windows desktop hover-translation &amp; OCR dictionary overlay for English PC games (offline ECDICT + non-intrusive popup + global hotkeys).



# 📖 Game Hover Dict

A lightweight Windows desktop **hover-to-translate & OCR dictionary overlay** designed for playing English PC games (supports both **Borderless Fullscreen** and **Windowed** mode).

## ✨ Key Features

- **Mouse Hover OCR Lookup**: Pause your cursor over any in-game English word for ~0.4s to automatically capture the surrounding region, run local OCR, and display a **non-focus-stealing floating card** with **English definitions, Chinese translations, phonetics, and word lemmatization**.
- **Built-in Offline EN–ZH Dictionary**: Powered by SQLite + ECDICT (~770k entries when built) with automatic lemmatization (e.g., `enemies → enemy`, `went → go`).
- **Manual Lookup & Vocabulary Book**: Includes an interactive lookup window with live suggestions, search history, favorites/vocabulary list, TTS pronunciation, and optional online sentence translation.
- **Global Hotkeys & System Tray**:
  - `Ctrl + Shift + S` — Toggle hover OCR capture on/off
  - `Ctrl + Shift + D` — Show/hide the manual lookup window

## 🚀 Quick Start

### Option 1: Portable Windows `.exe` (Recommended)
1. Download `GameHoverDict-Windows.zip` from **Releases**.
2. Extract the archive and double-click `GameHoverDict.exe` (keep the `data/` folder in the same directory).

### Option 2: Run from Source
```powershell
pip install -r requirements.txt
python -m game_hover_dict.main
```
Or double-click `run.bat`. Pass `--minimized` to start minimized in the system tray.

### Build Full Offline Dictionary (~770k entries)
```powershell
python -m scripts.build_dict
```
(If not built yet, the app automatically falls back to the bundled seed dictionary so it works out of the box.)

### Optional: Higher Accuracy on Stylized Game Fonts
```powershell
pip install rapidocr-onnxruntime
```
When not installed, the app automatically uses Windows built-in WinRT OCR.
