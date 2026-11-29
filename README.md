# Game Hover Dict（英文游戏悬停取词词典插件）

面向 Windows 英文 PC 游戏的轻量级桌面悬浮查词插件（支持**无边框全屏**与**窗口模式**）。

## 核心功能
- **鼠标悬停自动取词**：鼠标在游戏内静止约 `0.4s` 自动截取光标周围区域并本地 OCR 识别单词，弹出**不抢游戏焦点**的悬浮卡片，同时显示**英文释义 + 中文翻译 + 音标 + 词形还原**。
- **内置离线英汉词典**：基于 SQLite + ECDICT 词库，支持词形还原（如 `enemies -> enemy`、`went -> go`）。
- **内置手动查词面板**：支持手动输入英文实时联想查词、历史记录、生词本收藏、以及可选在线整句翻译。
- **全局热键 & 系统托盘**：
  - `Ctrl + Shift + S`：一键暂停 / 开启悬停取词
  - `Ctrl + Shift + D`：呼出 / 隐藏内置手动查词面板

## 快速启动
```powershell
python -m game_hover_dict.main
```
或直接双击 `run.bat`。启动后可用 `--minimized` 直接驻留系统托盘。

## 构建完整离线 ECDICT 词库（约 77 万词条）
```powershell
python -m scripts.build_dict
```
（未运行构建前，程序会自动使用内置精简词库保证立即运行。）

## 可选：提升游戏花体/特殊字体 OCR 识别率
```powershell
pip install rapidocr-onnxruntime
```
未安装时会自动使用 Windows 内置原生 OCR（WinRT）。
