from __future__ import annotations

"""
Local Wispr-Flow-style Speech-to-Text for NEXUS.
- Uses cached `Systran/faster-whisper-base` on CPU (int8) — 0 MB RTX 3050 VRAM.
- Decodes audio via `ffmpeg` -> 16 kHz mono float32 PCM NumPy array instead of PyAV,
  completely eliminating the `faster-whisper 1.2.1` + `av 19.x` `metadata_errors` crash
  across .webm/opus, .wav, .mp4, .m4a, and .ogg recordings.
- Applies lightweight filler-word removal, stutter dedupe, and punctuation cleanup
  matching the clean dictation feel of Wispr Flow / Handy / OpenWhispr.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from typing import Any, Dict

_FILLER_RE = re.compile(
    r"\b(?:um+|uh+|erm+|er+|hmm+|ah+|you know|i mean|sort of|kind of)\b[,\s]*",
    flags=re.IGNORECASE,
)
# Only collapse accidental stutters on common filler/function words — never real repeated words like "Boom boom"!
_STUTTER_RE = re.compile(r"\b(the|to|a|an|i|in|on|of|and|for|my|is|it)\s+\1\b", flags=re.IGNORECASE)
_SPACE_RE = re.compile(r"\s{2,}")


def clean_dictation_text(raw: str) -> str:
    """Strip filler words, duplicate stutters, and normalize spacing/capitalization."""
    text = (raw or "").strip()
    if not text:
        return ""
    text = _FILLER_RE.sub("", text)
    text = _STUTTER_RE.sub(r"\1", text)
    text = _SPACE_RE.sub(" ", text).strip(" ,")
    if text:
        text = text[0].upper() + text[1:]
    # Capitalize standalone English pronoun "i"
    text = re.sub(r"\bi\b", "I", text)
    # Restore common technical brand casing cleanly (no demo-specific words)
    for wrong, right in (
        (r"\byoutube\b", "YouTube"),
        (r"\bchrome\b", "Chrome"),
        (r"\bnexus\b", "NEXUS"),
        (r"\bgithub\b", "GitHub"),
        (r"\bnotepad\b", "Notepad"),
        (r"\bantigravity\b", "Antigravity"),
    ):
        text = re.sub(wrong, right, text, flags=re.IGNORECASE)
    return text.strip()


def _decode_audio_to_float32(input_path: str):
    """
    Decode any audio container (.webm, .wav, .mp4, .m4a, .ogg) to a 1D float32 NumPy
    array at 16 kHz mono using ffmpeg (bypasses PyAV 19 `metadata_errors` incompatibility).
    Falls back to Python stdlib `wave` for simple PCM WAV if ffmpeg is absent.
    """
    import numpy as np  # type: ignore

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        cmd = [
            ffmpeg_bin,
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            input_path,
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if proc.returncode != 0:
            err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg decode failed: {err[:200]}")
        if not proc.stdout:
            return np.zeros((0,), dtype=np.float32)
        return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0

    # Pure-stdlib fallback for uncompressed 16-bit PCM WAV
    with wave.open(input_path, "rb") as wf:
        if wf.getsampwidth() != 2:
            raise RuntimeError("Install ffmpeg to decode compressed or non-16-bit audio.")
        raw = wf.readframes(wf.getnframes())
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        channels = wf.getnchannels()
        if channels > 1:
            arr = arr.reshape(-1, channels).mean(axis=1)
        return arr


def _load_whisper_model():
    from faster_whisper import WhisperModel  # type: ignore

    return WhisperModel("base", device="cpu", compute_type="int8")


_CACHED_MODEL = None
_MODEL_LOCK = threading.Lock()
_WARMING = False
_LAST_USED_AT: float = 0.0
_IDLE_UNLOAD_SEC: float = 300.0  # Auto-unload CPU Whisper model after 5 min idle

# Keep prompt neutral/minimal so Whisper never echoes fake command verbs on quiet audio.
_DEFAULT_INITIAL_PROMPT = ""


def whisper_status() -> Dict[str, Any]:
    with _MODEL_LOCK:
        loaded = _CACHED_MODEL is not None
        last = _LAST_USED_AT
    idle_sec = round(max(0.0, time.monotonic() - last), 1) if (loaded and last > 0) else 0.0
    return {
        "loaded": loaded,
        "warming": _WARMING,
        "idle_seconds": idle_sec,
        "idle_unload_sec": _IDLE_UNLOAD_SEC,
        "vram_mb": 0,
    }


def unload_whisper(only_if_idle_sec: float = 0.0) -> bool:
    """Release cached faster-whisper CPU model to reclaim ~250–400 MB RAM."""
    global _CACHED_MODEL, _LAST_USED_AT
    with _MODEL_LOCK:
        if _CACHED_MODEL is None:
            return False
        if only_if_idle_sec > 0 and _LAST_USED_AT > 0:
            if (time.monotonic() - _LAST_USED_AT) < only_if_idle_sec:
                return False
        _CACHED_MODEL = None
        _LAST_USED_AT = 0.0
    import gc

    gc.collect()
    return True


def warmup_whisper_async() -> None:
    """Silently preload faster-whisper-base in a daemon thread to avoid first-click freeze."""
    global _WARMING, _LAST_USED_AT
    with _MODEL_LOCK:
        if _CACHED_MODEL is not None or _WARMING:
            return
        _WARMING = True

    def _job() -> None:
        global _CACHED_MODEL, _WARMING, _LAST_USED_AT
        try:
            import faster_whisper  # type: ignore  # noqa: F401

            model = _load_whisper_model()
            with _MODEL_LOCK:
                _CACHED_MODEL = model
                _LAST_USED_AT = time.monotonic()
        except Exception:
            pass
        finally:
            with _MODEL_LOCK:
                _WARMING = False

    threading.Thread(target=_job, daemon=True, name="nexus-whisper-warmup").start()


def transcribe_wispr_local(audio_bytes: bytes, suffix: str = ".webm") -> Dict[str, Any]:
    """Transcribe audio completely offline via ffmpeg + faster-whisper-base (CPU int8) + Wispr cleanup."""
    global _CACHED_MODEL
    t0 = time.perf_counter()
    try:
        import faster_whisper  # type: ignore  # noqa: F401
    except ImportError:
        return {
            "ok": False,
            "raw_text": "",
            "text": "",
            "engine": "browser_web_speech_fallback",
            "note": "faster-whisper is not installed yet. Browser speech recognition works as a fallback.",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    try:
        import numpy as np  # type: ignore

        audio_np = _decode_audio_to_float32(tmp_path)
        if audio_np.size < 1600:
            return {
                "ok": False,
                "raw_text": "",
                "text": "",
                "engine": "faster-whisper-base-cpu-int8",
                "note": "Recording was too short or silent. Hold/speak a little longer and try again.",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        # Lightweight RMS speech energy gate prevents Whisper hallucinations on silence/noise
        rms = float(np.sqrt(np.mean(audio_np ** 2)))
        if rms < 0.008:
            return {
                "ok": False,
                "raw_text": "",
                "text": "",
                "engine": "faster-whisper-base-cpu-int8",
                "note": "No clear speech detected. Speak a little closer to the mic and try again.",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        global _LAST_USED_AT
        if _CACHED_MODEL is None:
            with _MODEL_LOCK:
                if _CACHED_MODEL is None:
                    _CACHED_MODEL = _load_whisper_model()
        _LAST_USED_AT = time.monotonic()
        duration_sec = float(audio_np.size) / 16000.0
        # Short commands (<3.5s) like "Open Notepad" should never be stripped by aggressive VAD.
        use_vad = duration_sec >= 3.5
        kwargs: Dict[str, Any] = {
            "beam_size": 1,
            "vad_filter": use_vad,
            "vad_parameters": {"min_silence_duration_ms": 350} if use_vad else None,
        }
        if _DEFAULT_INITIAL_PROMPT:
            kwargs["initial_prompt"] = _DEFAULT_INITIAL_PROMPT
        segments, info = _CACHED_MODEL.transcribe(audio_np, **kwargs)
        _LAST_USED_AT = time.monotonic()
        raw = " ".join(seg.text.strip() for seg in segments).strip()
        cleaned = clean_dictation_text(raw)
        if not cleaned:
            return {
                "ok": False,
                "raw_text": raw,
                "text": "",
                "engine": "faster-whisper-base-cpu-int8",
                "decoder": "ffmpeg_pcm_float32",
                "note": "Could not hear speech clearly.",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        return {
            "ok": True,
            "raw_text": raw,
            "text": cleaned,
            "language": getattr(info, "language", "en"),
            "engine": "faster-whisper-base-cpu-int8",
            "decoder": "ffmpeg_pcm_float32",
            "cleanup": "wispr_local_cleanup",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    except Exception as exc:
        return {
            "ok": False,
            "raw_text": "",
            "text": "",
            "engine": "faster-whisper-base-cpu-int8",
            "note": str(exc),
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
