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

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Dict, Tuple

_VOICE_LOG_PATH = Path(__file__).resolve().parents[4] / "personal" / "logs" / "voice.log"


def _log_stt(event: str, **fields: Any) -> None:
    if (os.environ.get("NEXUS_VOICE_LOG") or "").strip().lower() not in {"1", "true", "yes"}:
        return
    try:
        _VOICE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if _VOICE_LOG_PATH.exists() and _VOICE_LOG_PATH.stat().st_size > 512 * 1024:
            lines = _VOICE_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            _VOICE_LOG_PATH.write_text("\n".join(lines[-400:]) + "\n", encoding="utf-8")
        entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "src": "stt", "event": event, **fields}
        with _VOICE_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass

_FILLER_RE = re.compile(
    r"\b(?:um+|uh+|erm+|er+|hmm+|ah+|you know|i mean|sort of|kind of)\b[,\s]*",
    flags=re.IGNORECASE,
)
# Only collapse accidental stutters on common filler/function words — never real repeated words like "Boom boom"!
_STUTTER_RE = re.compile(r"\b(the|to|a|an|i|in|on|of|and|for|my|is|it|you)\s+\1\b", flags=re.IGNORECASE)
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
    # Restore common technical brand casing, collapse Whisper split brand tokens,
    # and repair strictly word-bounded English command homophones (zero collateral edits).
    for wrong, right in (
        (r"\byou[\s-]*tube\b", "YouTube"),
        (r"\bnote[\s-]*pad\b", "Notepad"),
        (r"\banti[\s-]*gravity\b", "Antigravity"),
        (r"\bgit[\s-]*hub\b", "GitHub"),
        (r"\bwhats[\s-]*app\b", "WhatsApp"),
        (r"\bstack[\s-]*over[\s-]*flow\b", "Stack Overflow"),
        (r"\bchat[\s-]*gpt\b", "ChatGPT"),
        (r"\bvs[\s-]*code\b", "VS Code"),
        (r"\bsee\s+code\b", "VS Code"),
        (r"\b(?<!be)low[\s-]*five\b", "lo-fi"),
        (r"\blo\s*fi\b", "lo-fi"),
        (r"\bwind[\s-]*surf\b", "Windsurf"),
        (r"\bchrome\b", "Chrome"),
        (r"\bnexus\b", "NEXUS"),
    ):
        text = re.sub(wrong, right, text, flags=re.IGNORECASE)
    return text.strip()


def _is_english_latin_text(text: str, min_latin_ratio: float = 0.7) -> bool:
    """Ensure transcribed output is primarily ASCII Latin English (blocks Arabic/Urdu/CJK hallucinations)."""
    letters = [ch for ch in (text or "") if ch.isalpha()]
    if not letters:
        return False
    latin = sum(1 for ch in letters if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    return (latin / len(letters)) >= min_latin_ratio


def _decode_audio_to_float32(input_path: str) -> Tuple[Any, str]:
    """
    Decode any audio container (.webm, .wav, .mp4, .m4a, .ogg) to a 1D float32 NumPy
    array at 16 kHz mono.
    - Fast path: uncompressed 16 kHz 16-bit PCM WAV (from floating_mic.pyw) is decoded
      directly in-memory via stdlib `wave` (<1 ms, zero ffmpeg subprocess overhead).
    - Compressed/other formats: decoded via `ffmpeg` (bypasses PyAV 19 `metadata_errors`).
    """
    import numpy as np  # type: ignore

    if input_path.lower().endswith(".wav"):
        try:
            with wave.open(input_path, "rb") as wf:
                if wf.getsampwidth() == 2 and wf.getframerate() == 16000 and wf.getcomptype() == "NONE":
                    raw = wf.readframes(wf.getnframes())
                    if not raw:
                        return np.zeros((0,), dtype=np.float32), "wav_pcm_float32"
                    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                    channels = wf.getnchannels()
                    if channels > 1:
                        arr = arr.reshape(-1, channels).mean(axis=1)
                    return arr, "wav_pcm_float32"
        except Exception:
            # Fall through to ffmpeg for unusual WAV headers/codecs
            pass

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
            return np.zeros((0,), dtype=np.float32), "ffmpeg_pcm_float32"
        return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0, "ffmpeg_pcm_float32"

    # Pure-stdlib fallback for uncompressed 16-bit PCM WAV
    with wave.open(input_path, "rb") as wf:
        if wf.getsampwidth() != 2:
            raise RuntimeError("Install ffmpeg to decode compressed or non-16-bit audio.")
        raw = wf.readframes(wf.getnframes())
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        channels = wf.getnchannels()
        if channels > 1:
            arr = arr.reshape(-1, channels).mean(axis=1)
        return arr, "wav_pcm_float32"


def _normalize_speech_audio(audio_np: Any, target_rms: float = 0.08, max_gain: float = 4.0) -> Any:
    """Remove DC offset and gently boost quiet speech without amplifying pure silence or clipping."""
    import numpy as np  # type: ignore

    if audio_np.size == 0:
        return audio_np
    arr = audio_np.astype(np.float32, copy=False)
    arr = arr - float(np.mean(arr))
    rms = float(np.sqrt(np.mean(arr ** 2)))
    # Skip gain adjustment if already well-leveled (e.g., pre-conditioned by floating_mic.pyw).
    if rms < 0.008 or rms >= 0.06:
        return arr
    peak = float(np.max(np.abs(arr)))
    gain = min(max_gain, target_rms / rms)
    if peak > 0.0:
        gain = min(gain, 0.95 / peak)
    if gain > 1.05:
        arr = np.clip(arr * gain, -1.0, 1.0)
    return arr


def _resolve_whisper_model_name() -> str:
    """
    Select the best cached faster-whisper model on CPU (int8).
    - If NEXUS_WHISPER_MODEL is explicitly set: use it if cached (or 'base'), else fall back to 'base'.
    - If NEXUS_WHISPER_MODEL is unset/empty: prefer 'small.en' when cached, else fall back to 'base'.
    """
    from pathlib import Path

    hf_hub = Path.home() / ".cache" / "huggingface" / "hub"
    raw_env = (os.environ.get("NEXUS_WHISPER_MODEL") or "").strip()
    if raw_env:
        if raw_env == "base":
            return "base"
        if (hf_hub / f"models--Systran--faster-whisper-{raw_env}").exists():
            return raw_env
        return "base"
    if (hf_hub / "models--Systran--faster-whisper-small.en").exists():
        return "small.en"
    return "base"


def resolve_active_stt_engine() -> str:
    """Resolve the active local English-only STT engine (prefers variable-length ONNX when ready)."""
    requested = (os.environ.get("NEXUS_STT_ENGINE") or "auto").strip().lower()
    if requested != "whisper":
        from app.voice.stt_onnx import detect_onnx_stt_models

        info = detect_onnx_stt_models()
        if requested in {"auto", "parakeet"} and info["parakeet_ready"]:
            return "parakeet-tdt-0.6b-v2-cpu-int8"
        if requested in {"auto", "moonshine"} and (info["moonshine_base_ready"] or info["moonshine_tiny_ready"]):
            variant = "base" if info["moonshine_base_ready"] else "tiny"
            return f"moonshine-{variant}-en-cpu-int8"
    return f"faster-whisper-{_resolve_whisper_model_name()}-cpu-int8"


def _whisper_cpu_threads() -> int:
    """Cap CPU threads to P-core count (e.g. 6 on i7-12650H) to avoid E-core stragglers."""
    raw = (os.environ.get("NEXUS_WHISPER_CPU_THREADS") or "").strip()
    if raw.isdigit():
        return max(1, min(16, int(raw)))
    logical = os.cpu_count() or 4
    return max(2, min(6, logical // 2))


def _load_whisper_model(model_name: str | None = None):
    from faster_whisper import WhisperModel  # type: ignore

    chosen = model_name or _resolve_whisper_model_name()
    device = (os.environ.get("NEXUS_WHISPER_DEVICE") or "cpu").strip().lower()
    if device not in {"cpu", "cuda", "auto"}:
        device = "cpu"
    if device == "cuda":
        try:
            return WhisperModel(chosen, device="cuda", compute_type="int8_float16")
        except Exception:
            device = "cpu"
    return WhisperModel(
        chosen,
        device="cpu",
        compute_type="int8",
        cpu_threads=_whisper_cpu_threads(),
        num_workers=1,
    )


_CACHED_MODEL = None
_CACHED_MODEL_NAME: str = ""
_MODEL_LOCK = threading.Lock()
_WARMING = False
_LAST_USED_AT: float = 0.0
_IDLE_UNLOAD_SEC: float = 300.0  # Auto-unload CPU Whisper model after 5 min idle

# Clean accented English speech on faster-whisper-small.en commonly scores ~0.35-0.45 exp(avg_logprob);
# 0.28 keeps genuinely noisy/hallucinated clips flagged without rejecting clear user speech.
_LOW_CONFIDENCE_THRESHOLD = 0.28


def whisper_status() -> Dict[str, Any]:
    with _MODEL_LOCK:
        loaded = _CACHED_MODEL is not None
        last = _LAST_USED_AT
        model_name = _CACHED_MODEL_NAME or _resolve_whisper_model_name()
    idle_sec = round(max(0.0, time.monotonic() - last), 1) if (loaded and last > 0) else 0.0
    return {
        "loaded": loaded,
        "model": model_name,
        "warming": _WARMING,
        "idle_seconds": idle_sec,
        "idle_unload_sec": _IDLE_UNLOAD_SEC,
        "vram_mb": 0,
    }


def unload_whisper(only_if_idle_sec: float = 0.0) -> bool:
    """Release cached faster-whisper CPU model to reclaim ~250–400 MB RAM."""
    global _CACHED_MODEL, _CACHED_MODEL_NAME, _LAST_USED_AT
    with _MODEL_LOCK:
        if _CACHED_MODEL is None:
            return False
        if only_if_idle_sec > 0 and _LAST_USED_AT > 0:
            if (time.monotonic() - _LAST_USED_AT) < only_if_idle_sec:
                return False
        _CACHED_MODEL = None
        _CACHED_MODEL_NAME = ""
        _LAST_USED_AT = 0.0
    import gc

    gc.collect()
    return True


def warmup_whisper_async() -> None:
    """Silently preload preferred faster-whisper CPU model in a daemon thread to avoid first-click freeze."""
    global _WARMING, _LAST_USED_AT
    with _MODEL_LOCK:
        if _CACHED_MODEL is not None or _WARMING:
            return
        _WARMING = True

    def _job() -> None:
        global _CACHED_MODEL, _CACHED_MODEL_NAME, _WARMING, _LAST_USED_AT
        try:
            import faster_whisper  # type: ignore  # noqa: F401

            model_name = _resolve_whisper_model_name()
            model = _load_whisper_model(model_name)
            with _MODEL_LOCK:
                _CACHED_MODEL = model
                _CACHED_MODEL_NAME = model_name
                _LAST_USED_AT = time.monotonic()
        except Exception:
            pass
        finally:
            with _MODEL_LOCK:
                _WARMING = False

    threading.Thread(target=_job, daemon=True, name="nexus-whisper-warmup").start()


def _confidence_from_groq_verbose_json(raw: Dict[str, Any]) -> Tuple[float, float]:
    """Extract safe bounded (confidence, no_speech_prob) from Groq `verbose_json` segments."""
    segments = raw.get("segments") if isinstance(raw, dict) else None
    if not isinstance(segments, list) or not segments:
        return 0.85, 0.0
    lps = []
    nsps = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        alp = seg.get("avg_logprob")
        if isinstance(alp, (int, float)):
            lps.append(float(alp))
        nsp = seg.get("no_speech_prob")
        if isinstance(nsp, (int, float)):
            nsps.append(float(nsp))
    if lps:
        avg_lp = max(-20.0, min(0.0, sum(lps) / len(lps)))
        conf = round(max(0.0, min(1.0, math.exp(avg_lp))), 3)
    else:
        conf = 0.85
    avg_nsp = round(max(0.0, min(1.0, sum(nsps) / len(nsps))), 3) if nsps else 0.0
    return conf, avg_nsp


def transcribe_wispr_local(
    audio_bytes: bytes,
    suffix: str = ".webm",
    *,
    groq_api_key: str | None = None,
    strict_gemini: bool | None = None,
) -> Dict[str, Any]:
    """Transcribe audio via optional Groq Free Tier (env or keyring key) or offline English STT."""
    global _CACHED_MODEL, _CACHED_MODEL_NAME
    t0 = time.perf_counter()

    # Optional headless Groq STT fast-path (no UI change; falls back to local STT on cooldown/429/offline).
    groq_key = (
        groq_api_key if groq_api_key is not None else (os.environ.get("GROQ_API_KEY") or "")
    ).strip()
    is_strict_gemini = (
        bool(strict_gemini)
        if strict_gemini is not None
        else ((os.environ.get("NEXUS_STRICT_GEMINI") or "").strip().lower() in {"1", "true", "yes"})
    )
    if groq_key and not is_strict_gemini and audio_bytes:
        try:
            from app.llm.groq_client import transcribe_with_groq

            groq_model = (os.environ.get("GROQ_STT_MODEL") or "whisper-large-v3-turbo").strip()
            g_res = transcribe_with_groq(
                audio_bytes,
                api_key=groq_key,
                model=groq_model,
                filename=f"mic{suffix or '.wav'}",
            )
            if g_res is None:
                _log_stt("groq_fallback_to_local", engine=f"groq-{groq_model}", reason="unavailable_or_cooldown")
            else:
                raw_g = str(g_res.get("text") or "").strip()
                cleaned_g = clean_dictation_text(raw_g)
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                if cleaned_g and _is_english_latin_text(cleaned_g):
                    conf_g, nsp_g = _confidence_from_groq_verbose_json(g_res.get("raw") or {})
                    low_conf_g = conf_g < _LOW_CONFIDENCE_THRESHOLD
                    _log_stt(
                        "transcribe_ok",
                        engine=f"groq-{groq_model}",
                        decoder="groq_api",
                        confidence=conf_g,
                        no_speech_prob=nsp_g,
                        low_confidence=low_conf_g,
                        raw_text=raw_g,
                        text=cleaned_g,
                        latency_ms=latency_ms,
                    )
                    return {
                        "ok": True,
                        "raw_text": raw_g,
                        "text": cleaned_g,
                        "language": "en",
                        "confidence": conf_g,
                        "no_speech_prob": nsp_g,
                        "low_confidence": low_conf_g,
                        "engine": f"groq-{groq_model}",
                        "decoder": "groq_api",
                        "cleanup": "wispr_local_cleanup",
                        "latency_ms": latency_ms,
                    }
                _log_stt(
                    "groq_fallback_to_local",
                    engine=f"groq-{groq_model}",
                    reason="empty_or_non_english",
                    raw_text=raw_g,
                )
        except Exception:
            _log_stt("groq_fallback_to_local", engine="groq", reason="exception")

    model_name = _resolve_whisper_model_name()
    engine_label = f"faster-whisper-{model_name}-cpu-int8"
    has_faster_whisper = True
    try:
        import faster_whisper  # type: ignore  # noqa: F401
    except ImportError:
        has_faster_whisper = False

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    try:
        import numpy as np  # type: ignore

        audio_np, decoder_name = _decode_audio_to_float32(tmp_path)
        if audio_np.size < 1600:
            return {
                "ok": False,
                "raw_text": "",
                "text": "",
                "engine": engine_label,
                "decoder": decoder_name,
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
                "engine": engine_label,
                "decoder": decoder_name,
                "note": "No clear speech detected. Speak a little closer to the mic and try again.",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        audio_np = _normalize_speech_audio(audio_np)

        # Optional ultra-light TinyASR (`en`, INT4, ~35 MiB, 0 MiB VRAM) when explicitly selected or installed.
        requested_engine = (os.environ.get("NEXUS_STT_ENGINE") or "auto").strip().lower()
        if requested_engine == "tinyasr":
            from app.voice.stt_tinyasr import transcribe_tinyasr_english

            tiny_res = transcribe_tinyasr_english(audio_np, num_threads=_whisper_cpu_threads())
            if tiny_res is not None:
                raw_t = str(tiny_res.get("text") or "").strip()
                cleaned_t = clean_dictation_text(raw_t)
                if cleaned_t and _is_english_latin_text(cleaned_t):
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    return {
                        "ok": True,
                        "raw_text": raw_t,
                        "text": cleaned_t,
                        "language": "en",
                        "confidence": 0.9,
                        "no_speech_prob": 0.0,
                        "low_confidence": False,
                        "engine": tiny_res["engine"],
                        "decoder": decoder_name,
                        "cleanup": "wispr_local_cleanup",
                        "latency_ms": latency_ms,
                    }

        # Fast variable-length English-only ONNX STT (Parakeet / Moonshine) when installed & cached.
        if requested_engine != "whisper":
            from app.voice.stt_onnx import transcribe_onnx_english

            onnx_res = transcribe_onnx_english(
                audio_np,
                engine=requested_engine,
                num_threads=_whisper_cpu_threads(),
            )
            if onnx_res is not None:
                raw_o = str(onnx_res.get("text") or "").strip()
                cleaned_o = clean_dictation_text(raw_o)
                if cleaned_o and _is_english_latin_text(cleaned_o):
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    _log_stt(
                        "transcribe_ok",
                        engine=onnx_res["engine"],
                        decoder=decoder_name,
                        confidence=0.9,
                        no_speech_prob=0.0,
                        low_confidence=False,
                        raw_text=raw_o,
                        text=cleaned_o,
                        latency_ms=latency_ms,
                    )
                    return {
                        "ok": True,
                        "raw_text": raw_o,
                        "text": cleaned_o,
                        "language": "en",
                        "confidence": 0.9,
                        "no_speech_prob": 0.0,
                        "low_confidence": False,
                        "engine": onnx_res["engine"],
                        "decoder": decoder_name,
                        "cleanup": "wispr_local_cleanup",
                        "latency_ms": latency_ms,
                    }

        if not has_faster_whisper:
            return {
                "ok": False,
                "raw_text": "",
                "text": "",
                "engine": "browser_web_speech_fallback",
                "note": "Neither ONNX STT nor faster-whisper is installed. Browser speech recognition works as a fallback.",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        global _LAST_USED_AT
        with _MODEL_LOCK:
            if _CACHED_MODEL is None:
                _CACHED_MODEL = _load_whisper_model(model_name)
                _CACHED_MODEL_NAME = model_name
            model_ref = _CACHED_MODEL
            _LAST_USED_AT = time.monotonic()
        duration_sec = float(audio_np.size) / 16000.0
        # Only run Silero VAD on longer clips (>=4.0s) with generous padding so quieter trailing words aren't dropped.
        use_vad = duration_sec >= 4.0
        raw_beam = (os.environ.get("NEXUS_WHISPER_BEAM_SIZE") or "1").strip()
        beam_size = max(1, min(5, int(raw_beam))) if raw_beam.isdigit() else 1
        kwargs: Dict[str, Any] = {
            "language": "en",
            "task": "transcribe",
            "without_timestamps": True,
            "beam_size": beam_size,
            "best_of": 1 if beam_size == 1 else beam_size,
            "temperature": 0.0,
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "log_prob_threshold": -1.1,
            "vad_filter": use_vad,
        }
        if use_vad:
            kwargs["vad_parameters"] = {"min_silence_duration_ms": 500, "speech_pad_ms": 400}
        segments_iter, info = model_ref.transcribe(audio_np, **kwargs)
        segments = list(segments_iter)
        with _MODEL_LOCK:
            _LAST_USED_AT = time.monotonic()
        kept_texts = []
        logprobs = []
        no_speech_probs = []
        for seg in segments:
            nsp = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
            alp = float(getattr(seg, "avg_logprob", -0.3) or -0.3)
            txt = (seg.text or "").strip()
            if not txt:
                continue
            # Filter obvious non-speech/hallucinated segments
            if nsp > 0.72 and alp < -1.0:
                continue
            kept_texts.append(txt)
            logprobs.append(alp)
            no_speech_probs.append(nsp)
        raw = " ".join(kept_texts).strip()
        cleaned = clean_dictation_text(raw)
        avg_logprob = sum(logprobs) / len(logprobs) if logprobs else -2.0
        confidence = round(max(0.0, min(1.0, math.exp(avg_logprob))), 3)
        avg_no_speech = round(sum(no_speech_probs) / len(no_speech_probs), 3) if no_speech_probs else 1.0
        low_confidence = confidence < _LOW_CONFIDENCE_THRESHOLD
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not cleaned or not _is_english_latin_text(cleaned):
            is_non_english = bool(cleaned) and not _is_english_latin_text(cleaned)
            note = (
                "English-only mode is active — please speak clearly in English."
                if is_non_english
                else "Could not hear speech clearly."
            )
            _log_stt(
                "transcribe_rejected",
                engine=engine_label,
                decoder=decoder_name,
                dur_s=round(duration_sec, 2),
                rms=round(rms, 4),
                confidence=confidence,
                no_speech_prob=avg_no_speech,
                raw_text=raw,
                latency_ms=latency_ms,
                note=note,
            )
            return {
                "ok": False,
                "raw_text": raw,
                "text": "",
                "engine": engine_label,
                "decoder": decoder_name,
                "confidence": confidence,
                "no_speech_prob": avg_no_speech,
                "low_confidence": True,
                "note": note,
                "latency_ms": latency_ms,
            }
        _log_stt(
            "transcribe_ok",
            engine=engine_label,
            decoder=decoder_name,
            dur_s=round(duration_sec, 2),
            rms=round(rms, 4),
            confidence=confidence,
            no_speech_prob=avg_no_speech,
            low_confidence=low_confidence,
            raw_text=raw,
            text=cleaned,
            latency_ms=latency_ms,
        )
        return {
            "ok": True,
            "raw_text": raw,
            "text": cleaned,
            "language": "en",
            "confidence": confidence,
            "no_speech_prob": avg_no_speech,
            "low_confidence": low_confidence,
            "engine": engine_label,
            "decoder": decoder_name,
            "cleanup": "wispr_local_cleanup",
            "latency_ms": latency_ms,
        }
    except Exception as exc:
        return {
            "ok": False,
            "raw_text": "",
            "text": "",
            "engine": engine_label,
            "note": str(exc),
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
