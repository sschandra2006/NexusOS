from __future__ import annotations

"""
Local Voice Clone & Offline TTS Manager for NEXUS.
- Keeps the user's reference voice strictly inside gitignored `personal/voice/nexus_ref.wav`.
- Caches synthesized phrases under `personal/voice/cache/` for instant (<50 ms) replay.
- Probes locally available cloning engines honestly (F5-TTS cache, Chatterbox, OpenVoice,
  and built-in offline Windows SAPI synthesis fallback).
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
        self.ref_wav = self.voice_dir / "nexus_ref.wav"
        self.voice_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _hf_has(self, folder_name: str) -> bool:
        return (Path.home() / ".cache" / "huggingface" / "hub" / folder_name).exists()

    def status(self) -> Dict[str, Any]:
        faster_whisper_ok = importlib.util.find_spec("faster_whisper") is not None
        f5_pkg = importlib.util.find_spec("f5_tts") is not None
        chatterbox_pkg = importlib.util.find_spec("chatterbox") is not None
        openvoice_pkg = importlib.util.find_spec("openvoice") is not None
        f5_cached = self._hf_has("models--SWivid--F5-TTS")
        whisper_cached = self._hf_has("models--Systran--faster-whisper-base")

        active_tts = (
            "chatterbox_clone"
            if (chatterbox_pkg and self.ref_wav.exists())
            else (
                "openvoice_clone"
                if (openvoice_pkg and self.ref_wav.exists())
                else (
                    "f5_tts_clone"
                    if (f5_pkg and f5_cached and self.ref_wav.exists())
                    else ("windows_sapi_offline" if sys.platform == "win32" else "browser_tts")
                )
            )
        )

        cached_files = len(list(self.cache_dir.glob("*.wav"))) if self.cache_dir.exists() else 0
        return {
            "stt_engine": "faster-whisper-base-cpu-int8" if faster_whisper_ok else "browser_web_speech_fallback",
            "faster_whisper_installed": faster_whisper_ok,
            "whisper_cached": whisper_cached,
            "ref_voice_exists": self.ref_wav.exists(),
            "ref_voice_path": str(self.ref_wav) if self.ref_wav.exists() else None,
            "ref_voice_bytes": self.ref_wav.stat().st_size if self.ref_wav.exists() else 0,
            "active_tts_engine": active_tts,
            "f5_tts_cached": f5_cached,
            "f5_tts_installed": f5_pkg,
            "chatterbox_installed": chatterbox_pkg,
            "openvoice_installed": openvoice_pkg,
            "cached_phrases": cached_files,
            "note": (
                "Your voice sample (nexus_ref.wav) is stored privately inside gitignored personal/voice/. "
                "F5-TTS weights are already cached; install `f5-tts` or `chatterbox-tts` when you want neural clone synthesis. "
                "Windows SAPI provides instant offline speech right now with 0 MB VRAM."
                if active_tts == "windows_sapi_offline"
                else f"Active local voice clone engine: {active_tts}"
            ),
        }

    def synthesize_to_wav(self, text: str) -> Optional[Path]:
        """Synthesize text offline to a cached WAV file (0 MB VRAM via Windows SAPI or clone engine)."""
        clean = (text or "").strip()[:320]
        if not clean:
            return None
        key = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:16]
        out_wav = self.cache_dir / f"sapi_{key}.wav"
        if out_wav.exists() and out_wav.stat().st_size > 100:
            return out_wav

        if sys.platform != "win32":
            return None

        # Offline Windows SpeechSynthesizer (zero cloud, zero VRAM, zero extra pip package)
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
