"""Tkinter non-activating floating dictionary popup, lookup window, and Win32 tray."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk

from game_hover_dict.config import AppConfig, save_config
from game_hover_dict.dictionary import DictionaryService, LookupResult
from game_hover_dict.hover_monitor import CursorPoller, HoverStateMachine, Rect
from game_hover_dict.ocr_engine import OcrService
from game_hover_dict.speech import SpeechService
from game_hover_dict.translator import OnlineTranslator

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
SW_SHOWNOACTIVATE = 4

# Colors (dark HUD theme)
BG_MAIN = "#151922"
BG_CARD = "#1E2430"
BG_INPUT = "#252D3D"
BORDER_COLOR = "#354156"
FG_PRIMARY = "#F1F5F9"
FG_SECONDARY = "#CBD5E1"
FG_MUTED = "#94A3B8"
ACCENT_BLUE = "#60A5FA"
ACCENT_GOLD = "#FBBF24"
ACCENT_GREEN = "#34D399"


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor DPI awareness so screen grabs and popup coords align accurately."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _get_monitor_work_area(x: int, y: int) -> Rect:
    """Return monitor work area (left, top, right, bottom) containing (x, y)."""
    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    pt = wintypes.POINT(x, y)
    hmon = ctypes.windll.user32.MonitorFromPoint(pt, 2)  # MONITOR_DEFAULTTONEAREST
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
        r = info.rcWork
        return int(r.left), int(r.top), int(r.right), int(r.bottom)
    return 0, 0, 1920, 1080


def _make_window_noactivate(win: tk.Toplevel) -> int:
    """Apply WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST to a Tk Toplevel."""
    win.update_idletasks()
    hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
    ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new_style = ex_style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
    ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
    ctypes.windll.user32.SetWindowPos(
        hwnd,
        HWND_TOPMOST,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )
    return int(hwnd)


class HoverPopup:
    """Non-activating floating translation card shown near cursor."""

    def __init__(
        self,
        root: tk.Tk,
        config: AppConfig,
        on_toggle_wordbook: Callable[[str], bool],
        on_open_lookup: Callable[[str], None],
        on_translate_line: Callable[[str], None],
        on_speak: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self._on_toggle_wordbook = on_toggle_wordbook
        self._on_open_lookup = on_open_lookup
        self._on_translate_line = on_translate_line
        self._on_speak = on_speak

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.configure(bg=BORDER_COLOR)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", config.popup_opacity)
        self.win.withdraw()

        self._hwnd: int | None = None
        self._current_word = ""
        self._current_line = ""
        self._visible = False

        inner = tk.Frame(self.win, bg=BG_MAIN, padx=12, pady=10)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        header = tk.Frame(inner, bg=BG_MAIN)
        header.pack(fill="x")

        self.word_lbl = tk.Label(
            header,
            text="",
            bg=BG_MAIN,
            fg=ACCENT_BLUE,
            font=("Segoe UI", config.font_size + 3, "bold"),
            anchor="w",
        )
        self.word_lbl.pack(side="left")

        self.phonetic_lbl = tk.Label(
            header,
            text="",
            bg=BG_MAIN,
            fg=FG_MUTED,
            font=("Segoe UI", config.font_size),
            anchor="w",
            padx=6,
        )
        self.phonetic_lbl.pack(side="left")

        btn_bar = tk.Frame(header, bg=BG_MAIN)
        btn_bar.pack(side="right")

        self.speak_btn = self._mk_btn(btn_bar, "🔊", self._click_speak)
        self.speak_btn.pack(side="left", padx=2)
        self.star_btn = self._mk_btn(btn_bar, "☆", self._click_star)
        self.star_btn.pack(side="left", padx=2)
        self.line_btn = self._mk_btn(btn_bar, "译句", self._click_line)
        self.line_btn.pack(side="left", padx=2)
        self.open_btn = self._mk_btn(btn_bar, "查词", self._click_open)
        self.open_btn.pack(side="left", padx=2)
        self.close_btn = self._mk_btn(btn_bar, "✕", self.hide)
        self.close_btn.pack(side="left", padx=(2, 0))

        self.meta_lbl = tk.Label(
            inner,
            text="",
            bg=BG_MAIN,
            fg=ACCENT_GOLD,
            font=("Segoe UI", max(8, config.font_size - 1)),
            anchor="w",
            justify="left",
        )
        self.meta_lbl.pack(fill="x", pady=(2, 0))

        self.zh_lbl = tk.Label(
            inner,
            text="",
            bg=BG_MAIN,
            fg=FG_PRIMARY,
            font=("Microsoft YaHei UI", config.font_size + 1),
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self.zh_lbl.pack(fill="x", pady=(6, 0))

        self.en_lbl = tk.Label(
            inner,
            text="",
            bg=BG_MAIN,
            fg=FG_SECONDARY,
            font=("Segoe UI", config.font_size),
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self.en_lbl.pack(fill="x", pady=(6, 0))

        self.line_tr_lbl = tk.Label(
            inner,
            text="",
            bg=BG_CARD,
            fg=ACCENT_GREEN,
            font=("Microsoft YaHei UI", max(9, config.font_size - 1)),
            anchor="w",
            justify="left",
            wraplength=352,
            padx=8,
            pady=5,
        )

    def _mk_btn(self, parent: tk.Widget, text: str, cmd: Callable[[], None]) -> tk.Label:
        lbl = tk.Label(
            parent,
            text=text,
            bg=BG_INPUT,
            fg=FG_SECONDARY,
            font=("Microsoft YaHei UI", 8),
            padx=6,
            pady=2,
            cursor="hand2",
        )
        lbl.bind("<Button-1>", lambda _e: cmd())
        return lbl

    def _click_speak(self) -> None:
        if self._current_word and self._on_speak is not None:
            self._on_speak(self._current_word)

    def _click_star(self) -> None:
        if not self._current_word:
            return
        starred = self._on_toggle_wordbook(self._current_word)
        self.star_btn.configure(text="★" if starred else "☆", fg=ACCENT_GOLD if starred else FG_SECONDARY)

    def _click_line(self) -> None:
        if self._current_line:
            self.line_tr_lbl.configure(text="正在翻译上下文...")
            self.line_tr_lbl.pack(fill="x", pady=(8, 0))
            self._on_translate_line(self._current_line)

    def _click_open(self) -> None:
        self._on_open_lookup(self._current_word)

    def show_lookup(
        self,
        cursor_x: int,
        cursor_y: int,
        word: str,
        result: LookupResult | None,
        context_line: str,
        in_wordbook: bool,
        online_text: str | None = None,
    ) -> None:
        self._current_word = result.entry.word if result else word
        self._current_line = context_line

        if result is not None:
            entry = result.entry
            self.word_lbl.configure(text=entry.word)
            self.phonetic_lbl.configure(text=f"[{entry.phonetic}]" if entry.phonetic else "")
            meta_parts: list[str] = []
            if result.matched_from == "lemma" and entry.word.lower() != word.lower():
                meta_parts.append(f"原形 <- {word}")
            if entry.pos:
                meta_parts.append(entry.pos)
            if entry.tag:
                meta_parts.append(entry.tag)
            self.meta_lbl.configure(text="  |  ".join(meta_parts))
            self.zh_lbl.configure(text=entry.translation or "(暂无中文释义)")
            self.en_lbl.configure(text=f"EN: {entry.definition}" if entry.definition else "")
        else:
            self.word_lbl.configure(text=word)
            self.phonetic_lbl.configure(text="")
            self.meta_lbl.configure(text="未在本地词库命中")
            self.zh_lbl.configure(text="可点击右上角“译句”或开启在线翻译")
            self.en_lbl.configure(text=f"上下文: {context_line}" if context_line else "")

        self.star_btn.configure(
            text="★" if in_wordbook else "☆",
            fg=ACCENT_GOLD if in_wordbook else FG_SECONDARY,
        )

        if online_text:
            self.line_tr_lbl.configure(text=f"句意: {online_text}")
            self.line_tr_lbl.pack(fill="x", pady=(8, 0))
        else:
            self.line_tr_lbl.pack_forget()

        self.win.update_idletasks()
        w = max(240, self.win.winfo_reqwidth())
        h = max(90, self.win.winfo_reqheight())
        mon_l, mon_t, mon_r, mon_b = _get_monitor_work_area(cursor_x, cursor_y)

        pos_x = cursor_x + 18
        pos_y = cursor_y + 22
        if pos_x + w > mon_r - 8:
            pos_x = max(mon_l + 8, cursor_x - w - 14)
        if pos_y + h > mon_b - 8:
            pos_y = max(mon_t + 8, cursor_y - h - 14)

        self.win.geometry(f"{w}x{h}+{pos_x}+{pos_y}")
        self.win.attributes("-alpha", self.config.popup_opacity)
        if self._hwnd is None:
            self._hwnd = _make_window_noactivate(self.win)
        self.win.deiconify()
        self.win.lift()
        self._hwnd = _make_window_noactivate(self.win)
        ctypes.windll.user32.SetWindowPos(
            self._hwnd,
            HWND_TOPMOST,
            pos_x,
            pos_y,
            w,
            h,
            SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
        self._visible = True

    def update_line_translation(self, text: str) -> None:
        if not self._visible:
            return
        self.line_tr_lbl.configure(text=text)
        self.line_tr_lbl.pack(fill="x", pady=(8, 0))
        self.win.update_idletasks()
        w = max(240, self.win.winfo_reqwidth())
        h = max(90, self.win.winfo_reqheight())
        rect = self.get_rect()
        x = rect[0] if rect else self.win.winfo_x()
        y = rect[1] if rect else self.win.winfo_y()
        if self._hwnd is not None:
            ctypes.windll.user32.SetWindowPos(
                self._hwnd,
                HWND_TOPMOST,
                x,
                y,
                w,
                h,
                SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )

    def hide(self) -> None:
        if self._visible:
            if self._hwnd is not None:
                ctypes.windll.user32.ShowWindow(self._hwnd, 0)  # SW_HIDE
            self.win.withdraw()
            self._visible = False

    def get_rect(self) -> Rect | None:
        if not self._visible:
            return None
        if self._hwnd is not None:
            r = wintypes.RECT()
            if ctypes.windll.user32.GetWindowRect(self._hwnd, ctypes.byref(r)):
                return (int(r.left), int(r.top), int(r.right), int(r.bottom))
        x = self.win.winfo_x()
        y = self.win.winfo_y()
        return (x, y, x + self.win.winfo_width(), y + self.win.winfo_height())


class LookupWindow:
    """Built-in manual dictionary lookup, history, wordbook, and settings window."""

    def __init__(
        self,
        root: tk.Tk,
        config: AppConfig,
        config_path: Path,
        dict_service: DictionaryService,
        translator: OnlineTranslator,
        speech_service: SpeechService,
        on_config_changed: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self.root = root
        self.config = config
        self.config_path = config_path
        self.dict_service = dict_service
        self.translator = translator
        self.speech_service = speech_service
        self._on_config_changed = on_config_changed
        self._on_quit = on_quit

        self.win = tk.Toplevel(root)
        self.win.title("Game Hover Dict - 游戏内置英汉词典")
        self.win.geometry("620x520")
        self.win.configure(bg=BG_MAIN)
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        self.win.withdraw()

        self._current_word = ""
        self._build_ui()

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TNotebook", background=BG_MAIN, borderwidth=0)
        style.configure("TNotebook.Tab", background=BG_CARD, foreground=FG_SECONDARY, padding=(12, 6))
        style.map("TNotebook.Tab", background=[("selected", BG_INPUT)], foreground=[("selected", FG_PRIMARY)])

        top = tk.Frame(self.win, bg=BG_MAIN, padx=14, pady=12)
        top.pack(fill="x")

        self.status_badge = tk.Label(
            top,
            text="",
            bg=BG_CARD,
            fg=ACCENT_GREEN,
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=8,
            pady=4,
        )
        self.status_badge.pack(side="right")

        title_lbl = tk.Label(
            top,
            text="英文游戏查词助手",
            bg=BG_MAIN,
            fg=FG_PRIMARY,
            font=("Microsoft YaHei UI", 13, "bold"),
        )
        title_lbl.pack(side="left")

        search_row = tk.Frame(self.win, bg=BG_MAIN, padx=14)
        search_row.pack(fill="x")

        self.search_var = tk.StringVar()
        self.search_entry = tk.Entry(
            search_row,
            textvariable=self.search_var,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            insertbackground=FG_PRIMARY,
            relief="flat",
            font=("Segoe UI", 12),
        )
        self.search_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.search_entry.bind("<Return>", lambda _e: self.perform_lookup(self.search_var.get()))
        self.search_entry.bind("<KeyRelease>", self._on_typing)

        tk.Button(
            search_row,
            text="查词",
            command=lambda: self.perform_lookup(self.search_var.get()),
            bg=ACCENT_BLUE,
            fg="#0F172A",
            relief="flat",
            font=("Microsoft YaHei UI", 10, "bold"),
            padx=14,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            search_row,
            text="在线译句",
            command=self._online_translate_input,
            bg=BG_CARD,
            fg=FG_PRIMARY,
            relief="flat",
            font=("Microsoft YaHei UI", 10),
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left")

        self.suggest_list = tk.Listbox(
            self.win,
            height=4,
            bg=BG_CARD,
            fg=FG_SECONDARY,
            selectbackground=ACCENT_BLUE,
            selectforeground="#0F172A",
            relief="flat",
            font=("Segoe UI", 10),
        )
        self.suggest_list.bind("<<ListboxSelect>>", self._on_pick_suggestion)

        self.notebook = ttk.Notebook(self.win)
        self.notebook.pack(fill="both", expand=True, padx=14, pady=12)
        notebook = self.notebook

        # Tab 1: Definition
        tab_def = tk.Frame(notebook, bg=BG_CARD, padx=14, pady=12)
        notebook.add(tab_def, text="词典释义")

        def_hdr = tk.Frame(tab_def, bg=BG_CARD)
        def_hdr.pack(fill="x")

        self.res_word_lbl = tk.Label(
            def_hdr,
            text="输入英文单词或词组开始查询",
            bg=BG_CARD,
            fg=ACCENT_BLUE,
            font=("Segoe UI", 15, "bold"),
            anchor="w",
        )
        self.res_word_lbl.pack(side="left")

        self.res_phonetic_lbl = tk.Label(
            def_hdr,
            text="",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Segoe UI", 11),
            padx=8,
        )
        self.res_phonetic_lbl.pack(side="left")

        self.res_star_btn = tk.Button(
            def_hdr,
            text="☆ 收藏",
            command=self._toggle_current_wordbook,
            bg=BG_INPUT,
            fg=FG_SECONDARY,
            relief="flat",
            font=("Microsoft YaHei UI", 9),
            padx=10,
            pady=2,
            cursor="hand2",
        )
        self.res_star_btn.pack(side="right")

        self.res_speak_btn = tk.Button(
            def_hdr,
            text="🔊 朗读",
            command=self._speak_current_word,
            bg=BG_INPUT,
            fg=FG_SECONDARY,
            relief="flat",
            font=("Microsoft YaHei UI", 9),
            padx=10,
            pady=2,
            cursor="hand2",
        )
        self.res_speak_btn.pack(side="right", padx=(0, 6))

        self.res_meta_lbl = tk.Label(
            tab_def,
            text="",
            bg=BG_CARD,
            fg=ACCENT_GOLD,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self.res_meta_lbl.pack(fill="x", pady=(4, 6))

        self.res_text = tk.Text(
            tab_def,
            bg=BG_CARD,
            fg=FG_PRIMARY,
            relief="flat",
            wrap="word",
            font=("Microsoft YaHei UI", 11),
            state="disabled",
            height=12,
        )
        self.res_text.pack(fill="both", expand=True)

        # Tab 2: History & Wordbook
        tab_lists = tk.Frame(notebook, bg=BG_CARD, padx=12, pady=12)
        notebook.add(tab_lists, text="历史与生词本")

        cols = tk.Frame(tab_lists, bg=BG_CARD)
        cols.pack(fill="both", expand=True)

        left_col = tk.Frame(cols, bg=BG_CARD)
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 6))
        tk.Label(left_col, text="最近查词", bg=BG_CARD, fg=FG_MUTED, font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        self.history_list = tk.Listbox(left_col, bg=BG_INPUT, fg=FG_PRIMARY, relief="flat", font=("Segoe UI", 10))
        self.history_list.pack(fill="both", expand=True, pady=(4, 0))
        self.history_list.bind("<<ListboxSelect>>", lambda _e: self._select_from_listbox(self.history_list))

        right_col = tk.Frame(cols, bg=BG_CARD)
        right_col.pack(side="left", fill="both", expand=True, padx=(6, 0))
        tk.Label(right_col, text="生词本", bg=BG_CARD, fg=ACCENT_GOLD, font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        self.wordbook_list = tk.Listbox(right_col, bg=BG_INPUT, fg=FG_PRIMARY, relief="flat", font=("Segoe UI", 10))
        self.wordbook_list.pack(fill="both", expand=True, pady=(4, 0))
        self.wordbook_list.bind("<<ListboxSelect>>", lambda _e: self._select_from_listbox(self.wordbook_list))

        # Tab 3: Settings
        tab_cfg = tk.Frame(notebook, bg=BG_CARD, padx=14, pady=12)
        notebook.add(tab_cfg, text="插件设置")

        self.hover_enabled_var = tk.BooleanVar(value=self.config.hover_enabled)
        tk.Checkbutton(
            tab_cfg,
            text=f"开启鼠标悬停自动取词（快捷键：{self.config.toggle_hotkey}）",
            variable=self.hover_enabled_var,
            bg=BG_CARD,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=FG_PRIMARY,
            font=("Microsoft YaHei UI", 10),
            command=self._save_settings,
        ).pack(anchor="w", pady=4)

        self.online_var = tk.BooleanVar(value=self.config.online_translate_enabled)
        tk.Checkbutton(
            tab_cfg,
            text="本地词典未命中时尝试在线翻译（可选）",
            variable=self.online_var,
            bg=BG_CARD,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=FG_PRIMARY,
            font=("Microsoft YaHei UI", 10),
            command=self._save_settings,
        ).pack(anchor="w", pady=4)

        row_delay = tk.Frame(tab_cfg, bg=BG_CARD)
        row_delay.pack(fill="x", pady=6)
        tk.Label(row_delay, text="悬停触发延时 (ms):", bg=BG_CARD, fg=FG_SECONDARY, font=("Microsoft YaHei UI", 10)).pack(side="left")
        self.delay_var = tk.IntVar(value=self.config.hover_delay_ms)
        tk.Spinbox(
            row_delay,
            from_=150,
            to=2000,
            increment=50,
            textvariable=self.delay_var,
            width=8,
            bg=BG_INPUT,
            fg=FG_PRIMARY,
            relief="flat",
            command=self._save_settings,
        ).pack(side="left", padx=8)

        row_engine = tk.Frame(tab_cfg, bg=BG_CARD)
        row_engine.pack(fill="x", pady=6)
        tk.Label(row_engine, text="OCR 识词引擎:", bg=BG_CARD, fg=FG_SECONDARY, font=("Microsoft YaHei UI", 10)).pack(side="left")
        self.engine_var = tk.StringVar(value=self.config.ocr_engine)
        for val, label in [("auto", "自动"), ("rapidocr", "RapidOCR"), ("winrt", "Windows 原生")]:
            tk.Radiobutton(
                row_engine,
                text=label,
                value=val,
                variable=self.engine_var,
                bg=BG_CARD,
                fg=FG_PRIMARY,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                command=self._save_settings,
            ).pack(side="left", padx=6)

        self.auto_speak_var = tk.BooleanVar(value=self.config.auto_speak_on_hover)
        tk.Checkbutton(
            tab_cfg,
            text="悬停取词弹窗时自动朗读单词",
            variable=self.auto_speak_var,
            bg=BG_CARD,
            fg=FG_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=FG_PRIMARY,
            font=("Microsoft YaHei UI", 10),
            command=self._save_settings,
        ).pack(anchor="w", pady=4)

        row_tts = tk.Frame(tab_cfg, bg=BG_CARD)
        row_tts.pack(fill="x", pady=6)
        tk.Label(row_tts, text="语音朗读模式:", bg=BG_CARD, fg=FG_SECONDARY, font=("Microsoft YaHei UI", 10)).pack(side="left")
        self.tts_mode_var = tk.StringVar(value=self.config.tts_mode)
        for val, label in [("auto", "自动(在线+离线兜底)"), ("offline", "仅离线(Windows语音)"), ("online", "仅在线(Edge语音)")]:
            tk.Radiobutton(
                row_tts,
                text=label,
                value=val,
                variable=self.tts_mode_var,
                bg=BG_CARD,
                fg=FG_PRIMARY,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                command=self._save_settings,
            ).pack(side="left", padx=6)

        info = (
            f"当前内置离线词条数: {self.dict_service.entry_count()}\n"
            f"呼出手动查词快捷键: {self.config.lookup_hotkey}\n"
            "游戏提示：请将英语游戏设为【无边框全屏】或【窗口模式】，悬浮窗即可正常置顶且不抢游戏焦点。"
        )
        tk.Label(
            tab_cfg,
            text=info,
            bg=BG_INPUT,
            fg=FG_SECONDARY,
            font=("Microsoft YaHei UI", 9),
            justify="left",
            padx=10,
            pady=8,
        ).pack(fill="x", pady=(10, 8))

        tk.Button(
            tab_cfg,
            text="完全退出插件",
            command=self._on_quit,
            bg="#7F1D1D",
            fg=FG_PRIMARY,
            relief="flat",
            font=("Microsoft YaHei UI", 9),
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(anchor="e")

        self.refresh_status()
        self.refresh_lists()

    def refresh_status(self) -> None:
        self.hover_enabled_var.set(self.config.hover_enabled)
        self.online_var.set(self.config.online_translate_enabled)
        if self.config.hover_enabled:
            self.status_badge.configure(text="● 悬停取词运行中", fg=ACCENT_GREEN)
        else:
            self.status_badge.configure(text="⏸ 悬停取词已暂停", fg=ACCENT_GOLD)

    def refresh_lists(self) -> None:
        self.history_list.delete(0, "end")
        for w in self.dict_service.get_history():
            self.history_list.insert("end", w)
        self.wordbook_list.delete(0, "end")
        for w in self.dict_service.get_wordbook():
            self.wordbook_list.insert("end", w)

    def _save_settings(self) -> None:
        self.config.hover_enabled = bool(self.hover_enabled_var.get())
        self.config.online_translate_enabled = bool(self.online_var.get())
        self.config.auto_speak_on_hover = bool(self.auto_speak_var.get())
        try:
            self.config.hover_delay_ms = max(150, min(3000, int(self.delay_var.get())))
        except Exception:
            pass
        self.config.ocr_engine = self.engine_var.get()
        self.config.tts_mode = self.tts_mode_var.get()
        save_config(self.config, self.config_path)
        self.refresh_status()
        self._on_config_changed()

    def _on_typing(self, _event: object) -> None:
        q = self.search_var.get().strip()
        if not q or " " in q:
            self.suggest_list.pack_forget()
            return
        suggestions = self.dict_service.suggest(q, limit=6)
        if not suggestions:
            self.suggest_list.pack_forget()
            return
        self.suggest_list.delete(0, "end")
        for item in suggestions:
            self.suggest_list.insert("end", item)
        self.suggest_list.pack(fill="x", padx=14, pady=(4, 0), before=self.notebook)

    def _on_pick_suggestion(self, _event: object) -> None:
        sel = self.suggest_list.curselection()
        if not sel:
            return
        word = str(self.suggest_list.get(sel[0]))
        self.search_var.set(word)
        self.suggest_list.pack_forget()
        self.perform_lookup(word)

    def _select_from_listbox(self, box: tk.Listbox) -> None:
        sel = box.curselection()
        if not sel:
            return
        word = str(box.get(sel[0]))
        self.search_var.set(word)
        self.perform_lookup(word)

    def perform_lookup(self, raw_query: str) -> None:
        query = raw_query.strip()
        self.suggest_list.pack_forget()
        if not query:
            return
        res = self.dict_service.lookup(query)
        if res is not None:
            entry = res.entry
            self._current_word = entry.word
            self.dict_service.add_history(entry.word)
            self.res_word_lbl.configure(text=entry.word)
            self.res_phonetic_lbl.configure(text=f"[{entry.phonetic}]" if entry.phonetic else "")
            meta = []
            if res.matched_from == "lemma" and entry.word.lower() != query.lower():
                meta.append(f"原形还原 <- {query}")
            if entry.pos:
                meta.append(entry.pos)
            if entry.tag:
                meta.append(entry.tag)
            self.res_meta_lbl.configure(text="  |  ".join(meta))
            body = (
                f"【中文释义】\n{entry.translation or '暂无'}\n\n"
                f"【英文释义 (EN)】\n{entry.definition or 'None'}"
            )
            self._set_body(body)
            self._update_star_btn()
            self.refresh_lists()
            return

        self._current_word = query
        self.res_word_lbl.configure(text=query)
        self.res_phonetic_lbl.configure(text="")
        self.res_meta_lbl.configure(text="本地词典未收录此词条或短语")
        self._set_body("本地词典未找到完全匹配，可点击上方“在线译句”尝试翻译。")
        self._update_star_btn()

    def _online_translate_input(self) -> None:
        query = self.search_var.get().strip()
        if not query:
            return
        self._set_body("正在请求在线翻译...")

        def worker() -> None:
            tr = self.translator.translate(query)
            def apply() -> None:
                if tr.ok:
                    self._set_body(f"【在线翻译结果】\n{tr.text}\n\n【原文】\n{query}")
                else:
                    self._set_body(f"在线翻译失败（离线词典仍可用）:\n{tr.error}")
            self.root.after(0, apply)

        threading.Thread(target=worker, daemon=True).start()

    def _set_body(self, text: str) -> None:
        self.res_text.configure(state="normal")
        self.res_text.delete("1.0", "end")
        self.res_text.insert("1.0", text)
        self.res_text.configure(state="disabled")

    def _speak_current_word(self) -> None:
        text = self._current_word or self.search_var.get().strip()
        if text:
            self.speech_service.speak_async(text)

    def _toggle_current_wordbook(self) -> None:
        if not self._current_word:
            return
        self.dict_service.toggle_wordbook(self._current_word)
        self._update_star_btn()
        self.refresh_lists()

    def _update_star_btn(self) -> None:
        starred = self.dict_service.is_in_wordbook(self._current_word)
        self.res_star_btn.configure(
            text="★ 已收藏" if starred else "☆ 收藏",
            fg=ACCENT_GOLD if starred else FG_SECONDARY,
        )

    def show(self, word: str = "") -> None:
        if word:
            self.search_var.set(word)
            self.perform_lookup(word)
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        self.search_entry.focus_set()

    def hide(self) -> None:
        self.win.withdraw()

    def toggle(self) -> None:
        if self.win.state() == "withdrawn":
            self.show()
        else:
            self.hide()

    def get_rect(self) -> Rect | None:
        if self.win.state() == "withdrawn":
            return None
        x = self.win.winfo_x()
        y = self.win.winfo_y()
        return (x, y, x + self.win.winfo_width(), y + self.win.winfo_height())


# --- Pure ctypes Win32 System Tray Icon ---

WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
IDI_APPLICATION = 32512

WNDPROCTYPE = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)

_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_USER32.DefWindowProcW.argtypes = (
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
_USER32.DefWindowProcW.restype = ctypes.c_ssize_t


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROCTYPE),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class Win32TrayIcon:
    """Zero-dependency Windows system tray icon and context menu."""

    def __init__(
        self,
        on_toggle_hover: Callable[[], None],
        on_open_lookup: Callable[[], None],
        on_quit: Callable[[], None],
        is_hover_enabled: Callable[[], bool],
    ) -> None:
        self._on_toggle_hover = on_toggle_hover
        self._on_open_lookup = on_open_lookup
        self._on_quit = on_quit
        self._is_hover_enabled = is_hover_enabled
        self._hwnd: int | None = None
        self._thread: threading.Thread | None = None
        self._wndproc_ref = WNDPROCTYPE(self._wndproc)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="Win32Tray", daemon=True)
        self._thread.start()

    def update_tooltip(self, active: bool) -> None:
        if not self._hwnd:
            return
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_TIP
        nid.szTip = "Game Hover Dict (运行中)" if active else "Game Hover Dict (已暂停)"
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def stop(self) -> None:
        if self._hwnd:
            ctypes.windll.user32.PostMessageW(self._hwnd, 0x0010, 0, 0)  # WM_CLOSE

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = "GameHoverDictTrayClass"

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self._hwnd = user32.CreateWindowExW(
            0, cls_name, "GameHoverDictTray", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        hicon = user32.LoadIconW(None, IDI_APPLICATION)

        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = "Game Hover Dict (运行中)"
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self._hwnd = None

    def _show_menu(self, hwnd: int) -> None:
        user32 = ctypes.windll.user32
        hmenu = user32.CreatePopupMenu()
        hover_label = "暂停悬停取词 (Ctrl+Shift+S)" if self._is_hover_enabled() else "开启悬停取词 (Ctrl+Shift+S)"
        user32.AppendMenuW(hmenu, MF_STRING, 1001, hover_label)
        user32.AppendMenuW(hmenu, MF_STRING, 1002, "打开内置查词 (Ctrl+Shift+D)")
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, 1003, "退出插件")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(
            hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, hwnd, None
        )
        user32.DestroyMenu(hmenu)
        if cmd == 1001:
            self._on_toggle_hover()
        elif cmd == 1002:
            self._on_open_lookup()
        elif cmd == 1003:
            self._on_quit()

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TRAYICON:
            if lparam == WM_LBUTTONDBLCLK:
                self._on_open_lookup()
            elif lparam == WM_RBUTTONUP:
                self._show_menu(hwnd)
            return 0
        if msg == WM_DESTROY:
            ctypes.windll.user32.PostQuitMessage(0)
            return 0
        return int(_USER32.DefWindowProcW(hwnd, msg, wparam, lparam))


class GameHoverDictApp:
    """Top-level desktop application wiring hover OCR, dictionary, hotkeys, and UI."""

    def __init__(
        self,
        config: AppConfig,
        config_path: Path,
        dict_service: DictionaryService,
        ocr_service: OcrService,
        translator: OnlineTranslator,
        speech_service: SpeechService | None = None,
    ) -> None:
        enable_dpi_awareness()
        self.config = config
        self.config_path = config_path
        self.dict_service = dict_service
        self.ocr_service = ocr_service
        self.translator = translator
        self.speech_service = speech_service or SpeechService(mode=self.config.tts_mode)

        self.root = tk.Tk()
        self.root.withdraw()

        self.popup = HoverPopup(
            self.root,
            self.config,
            on_toggle_wordbook=self._toggle_wordbook,
            on_open_lookup=self.open_lookup_window,
            on_translate_line=self._translate_context_line,
            on_speak=self.speech_service.speak_async,
        )
        self.lookup_win = LookupWindow(
            self.root,
            self.config,
            self.config_path,
            self.dict_service,
            self.translator,
            self.speech_service,
            on_config_changed=self._apply_config,
            on_quit=self.quit,
        )

        self.state_machine = HoverStateMachine(
            dwell_ms=self.config.hover_delay_ms,
            move_tolerance_px=self.config.move_tolerance_px,
            enabled=self.config.hover_enabled,
        )
        self.poller = CursorPoller(
            self.state_machine,
            on_trigger=self._handle_hover_trigger,
            on_move_away=lambda _x, _y: self.root.after(0, self.popup.hide),
            get_excluded_rects=self._get_excluded_rects,
        )

        self._ocr_queue: queue.Queue[tuple[int, int]] = queue.Queue(maxsize=1)
        self._ocr_stop = threading.Event()
        self._ocr_thread = threading.Thread(target=self._ocr_worker, name="OcrWorker", daemon=True)

        self.tray = Win32TrayIcon(
            on_toggle_hover=lambda: self.root.after(0, self.toggle_hover),
            on_open_lookup=lambda: self.root.after(0, self.open_lookup_window),
            on_quit=lambda: self.root.after(0, self.quit),
            is_hover_enabled=lambda: self.config.hover_enabled,
        )

    def _get_excluded_rects(self) -> list[Rect]:
        rects: list[Rect] = []
        for r in (self.popup.get_rect(), self.lookup_win.get_rect()):
            if r is not None:
                rects.append(r)
        return rects

    def _apply_config(self) -> None:
        self.state_machine.dwell_ms = self.config.hover_delay_ms
        self.state_machine.move_tolerance_px = self.config.move_tolerance_px
        self.state_machine.set_enabled(self.config.hover_enabled)
        self.ocr_service.preferred_engine = self.config.ocr_engine
        self.speech_service.mode = self.config.tts_mode
        self.tray.update_tooltip(self.config.hover_enabled)

    def _handle_hover_trigger(self, x: int, y: int) -> None:
        try:
            while not self._ocr_queue.empty():
                self._ocr_queue.get_nowait()
            self._ocr_queue.put_nowait((x, y))
        except queue.Full:
            pass

    def _ocr_worker(self) -> None:
        while not self._ocr_stop.is_set():
            try:
                x, y = self._ocr_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                ocr_res = self.ocr_service.recognize_screen_point(
                    x,
                    y,
                    width=self.config.capture_width,
                    height=self.config.capture_height,
                )
                if not ocr_res.word:
                    continue
                lookup = self.dict_service.lookup(ocr_res.word)
                if lookup is not None:
                    self.dict_service.add_history(lookup.entry.word)
                target_word = lookup.entry.word if lookup else ocr_res.word
                starred = self.dict_service.is_in_wordbook(target_word)

                online_text: str | None = None
                if lookup is None and self.config.online_translate_enabled:
                    tr = self.translator.translate(ocr_res.context_line or ocr_res.word)
                    if tr.ok:
                        online_text = tr.text

                self.root.after(
                    0,
                    lambda cx=x, cy=y, w=ocr_res.word, lr=lookup, line=ocr_res.context_line, st=starred, ot=online_text: (
                        self.popup.show_lookup(cx, cy, w, lr, line, st, ot),
                        self.lookup_win.refresh_lists(),
                    ),
                )
                if self.config.auto_speak_on_hover:
                    self.speech_service.speak_async(target_word)
            except Exception as exc:
                import traceback
                traceback.print_exc()

    def _toggle_wordbook(self, word: str) -> bool:
        starred = self.dict_service.toggle_wordbook(word)
        self.lookup_win.refresh_lists()
        return starred

    def _translate_context_line(self, line: str) -> None:
        def worker() -> None:
            tr = self.translator.translate(line)
            msg = f"句意: {tr.text}" if tr.ok else f"在线翻译失败: {tr.error}"
            self.root.after(0, lambda: self.popup.update_line_translation(msg))

        threading.Thread(target=worker, daemon=True).start()

    def toggle_hover(self) -> None:
        self.config.hover_enabled = not self.config.hover_enabled
        save_config(self.config, self.config_path)
        self._apply_config()
        self.lookup_win.refresh_status()
        if not self.config.hover_enabled:
            self.popup.hide()

    def open_lookup_window(self, word: str = "") -> None:
        self.popup.hide()
        self.lookup_win.show(word)

    def run(self, show_lookup_on_start: bool = True) -> None:
        self._ocr_thread.start()
        self.poller.start()
        self.tray.start()
        if show_lookup_on_start:
            self.lookup_win.show()
        self.root.mainloop()

    def quit(self) -> None:
        self._ocr_stop.set()
        self.poller.stop()
        self.tray.stop()
        self.ocr_service.close()
        self.speech_service.close()
        self.dict_service.close()
        self.root.quit()
