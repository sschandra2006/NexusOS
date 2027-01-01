from __future__ import annotations

"""
Stateless Offline TTS Manager for NEXUS (0 MB VRAM, no voice cloning).
- Caches synthesized phrases under `personal/voice/cache/` for instant (<50 ms) replay.
- Reports active English-only STT engine status cleanly without storing or serving
  any personal voice reference samples.
"""

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional


class LocalVoiceManager:
    def __init__(self, vault_dir: Path) -> None:
        self.voice_dir = vault_dir / "voice"
        self.cache_dir = self.voice_dir / "cache"
        self.voice_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _hf_has(self, folder_name: str) -> bool:
        return (Path.home() / ".cache" / "huggingface" / "hub" / folder_name).exists()

    def status(self) -> Dict[str, Any]:
        faster_whisper_ok = importlib.util.find_spec("faster_whisper") is not None
        sherpa_ok = importlib.util.find_spec("sherpa_onnx") is not None
        from app.voice.stt import _resolve_whisper_model_name, resolve_active_stt_engine

        resolved_whisper = _resolve_whisper_model_name()
        active_stt = resolve_active_stt_engine()
        whisper_cached = self._hf_has(f"models--Systran--faster-whisper-{resolved_whisper}") or self._hf_has(
            "models--Systran--faster-whisper-base"
        )
        active_tts = "windows_sapi_offline" if sys.platform == "win32" else "browser_tts"
        cached_files = len(list(self.cache_dir.glob("*.wav"))) if self.cache_dir.exists() else 0
        return {
            "stt_engine": active_stt,
            "whisper_model": resolved_whisper,
            "faster_whisper_installed": faster_whisper_ok,
            "sherpa_onnx_installed": sherpa_ok,
            "whisper_cached": whisper_cached,
            "active_tts_engine": active_tts,
            "cached_phrases": cached_files,
            "note": (
                "Offline English-only STT (0 MB VRAM) with stateless Windows SAPI TTS."
                if active_tts == "windows_sapi_offline"
                else "Offline English-only STT (0 MB VRAM) with browser TTS fallback."
            ),
        }

    def synthesize_to_wav(self, text: str) -> Optional[Path]:
        """Synthesize text offline to a cached WAV file (0 MB VRAM via Windows SAPI)."""
        clean = (text or "").strip()[:320]
        if not clean:
            return None
        key = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:16]
        out_wav = self.cache_dir / f"sapi_{key}.wav"
        if out_wav.exists() and out_wav.stat().st_size > 100:
            return out_wav

        if sys.platform != "win32":
            return None

        # Fast path: in-process SAPI COM via pywin32 (avoids ~500 ms powershell.exe spawn per phrase)
        try:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore

            pythoncom.CoInitialize()
            try:
                stream = win32com.client.Dispatch("SAPI.SpFileStream")
                stream.Open(str(out_wav), 3, False)
                try:
                    voice = win32com.client.Dispatch("SAPI.SpVoice")
                    voice.Rate = 0
                    voice.AudioOutputStream = stream
                    voice.Speak(clean, 0)
                finally:
                    stream.Close()
            finally:
                pythoncom.CoUninitialize()
            if out_wav.exists() and out_wav.stat().st_size > 100:
                return out_wav
        except Exception:
            pass

        escaped = clean.replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 0; "
            f"$s.SetOutputToWaveFile('{str(out_wav).replace(chr(39), chr(39)*2)}'); "
            f"$s.Speak('{escaped}'); "
            "$s.Dispose();"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            if proc.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 100:
                return out_wav
        except Exception:
            pass
        return None
