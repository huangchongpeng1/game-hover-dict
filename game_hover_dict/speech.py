"""Offline (Windows SAPI) and online (Edge TTS) speech synthesis service."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Protocol


class SpeechBackend(Protocol):
    name: str

    def speak(self, text: str) -> bool:
        ...

    def stop(self) -> None:
        ...


_SAPI_PS_WORKER = r"""
$ErrorActionPreference = 'Stop'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voices = $synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'en-*' }
    if ($voices.Count -gt 0) {
        $synth.SelectVoice($voices[0].VoiceInfo.Name)
    }
} catch {}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $cmd = $line.Trim()
    if (-not $cmd) { continue }
    if ($cmd -eq '__QUIT__') { break }
    if ($cmd -eq '__STOP__') {
        try { $synth.SpeakAsyncCancelAll() } catch {}
        continue
    }
    try {
        $synth.SpeakAsyncCancelAll()
        $null = $synth.SpeakAsync($cmd)
    } catch {}
}
try { $synth.Dispose() } catch {}
"""


class WindowsSapiBackend:
    """100% offline Windows System.Speech TTS backend."""

    name = "offline"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._script_path = Path(tempfile.gettempdir()) / "game_hover_dict_sapi_tts.ps1"

    def _ensure_worker(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._script_path.write_text(_SAPI_PS_WORKER, encoding="utf-8")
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
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creation_flags,
        )
        return self._proc

    def speak(self, text: str) -> bool:
        cleaned = " ".join(text.split())
        if not cleaned:
            return False
        with self._lock:
            try:
                proc = self._ensure_worker()
                if proc.stdin is None:
                    return False
                proc.stdin.write(cleaned + "\n")
                proc.stdin.flush()
                return True
            except OSError:
                self.close()
                return False

    def stop(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._proc.stdin is not None:
                try:
                    self._proc.stdin.write("__STOP__\n")
                    self._proc.stdin.flush()
                except OSError:
                    pass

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


def _mci_send(cmd: str) -> int:
    return int(ctypes.windll.winmm.mciSendStringW(cmd, None, 0, None))


class EdgeTtsOnlineBackend:
    """Online neural TTS using edge-tts + WinMM playback with local MP3 cache."""

    name = "online"

    def __init__(self, voice: str = "en-US-AriaNeural", timeout_s: float = 5.0) -> None:
        self.voice = voice
        self.timeout_s = timeout_s
        self._lock = threading.Lock()
        self._cache_dir = Path(tempfile.gettempdir()) / "game_hover_dict_tts_cache"
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _synthesize_to_file(self, text: str, out_path: Path) -> None:
        import edge_tts  # type: ignore

        async def _run() -> None:
            comm = edge_tts.Communicate(text, self.voice)
            await asyncio.wait_for(comm.save(str(out_path)), timeout=self.timeout_s)

        asyncio.run(_run())

    def speak(self, text: str) -> bool:
        cleaned = " ".join(text.split())
        if not cleaned:
            return False

        key = hashlib.sha1(f"{self.voice}:{cleaned}".encode("utf-8")).hexdigest()
        mp3_path = self._cache_dir / f"{key}.mp3"

        if not mp3_path.exists() or mp3_path.stat().st_size == 0:
            try:
                self._synthesize_to_file(cleaned, mp3_path)
            except Exception:
                try:
                    if mp3_path.exists():
                        mp3_path.unlink()
                except OSError:
                    pass
                return False

        with self._lock:
            _mci_send("close ghd_tts")
            err = _mci_send(f'open "{mp3_path}" type mpegvideo alias ghd_tts')
            if err != 0:
                return False
            err = _mci_send("play ghd_tts")
            return err == 0

    def stop(self) -> None:
        with self._lock:
            _mci_send("close ghd_tts")

    def close(self) -> None:
        self.stop()


class SpeechService:
    """Coordinates online and offline TTS with async non-blocking playback."""

    def __init__(
        self,
        mode: str = "auto",
        offline_backend: SpeechBackend | None = None,
        online_backend: SpeechBackend | None = None,
    ) -> None:
        self.mode = mode  # "auto" | "offline" | "online"
        self._offline = offline_backend or WindowsSapiBackend()
        self._online = online_backend or EdgeTtsOnlineBackend()
        self._lock = threading.Lock()
        self._seq = 0

    def speak_sync(self, text: str) -> bool:
        cleaned = " ".join(text.split())
        if not cleaned:
            return False

        if self.mode == "offline":
            return self._offline.speak(cleaned)
        if self.mode == "online":
            return self._online.speak(cleaned)

        # "auto": prefer online neural voice, fall back to offline Windows SAPI
        if self._online.speak(cleaned):
            return True
        return self._offline.speak(cleaned)

    def speak_async(self, text: str) -> None:
        cleaned = " ".join(text.split())
        if not cleaned:
            return
        with self._lock:
            self._seq += 1
            my_seq = self._seq
        self.stop()

        def worker() -> None:
            with self._lock:
                if my_seq != self._seq:
                    return
            self.speak_sync(cleaned)

        threading.Thread(target=worker, name="TtsWorker", daemon=True).start()

    def stop(self) -> None:
        self._online.stop()
        self._offline.stop()

    def close(self) -> None:
        self.stop()
        if hasattr(self._online, "close"):
            self._online.close()
        if hasattr(self._offline, "close"):
            self._offline.close()
