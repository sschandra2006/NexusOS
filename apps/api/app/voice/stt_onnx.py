from __future__ import annotations

"""
Variable-length English-only ONNX STT adapter for NEXUS (0 MB GPU VRAM).

Eliminates Whisper's fixed 30-second encoder padding bottleneck on short English
desktop commands by routing to CPU `int8` AVX-VNNI runtimes via optional `sherpa-onnx`:
- `parakeet`: `sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8` (non-autoregressive FastConformer,
  contextual hotwords, zero repetition loops)
- `moonshine`: `sherpa-onnx-moonshine-base-en-int8` / `tiny-en-int8` (variable-length RoPE)

Gracefully returns `None` if `sherpa-onnx` or local ONNX model directories are absent
so `stt.py` falls back cleanly to `faster-whisper` without breaking startup or tests.
"""

import gc
import importlib.util
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

NEXUS_HOTWORDS: tuple[str, ...] = (
    "NEXUS",
    "Chrome",
    "YouTube",
    "Notepad",
    "Calculator",
    "Antigravity",
    "GitHub",
    "VS Code",
    "LinkedIn",
    "Gmail",
    "lo-fi",
    "minimize",
    "maximize",
    "screenshot",
    "volume",
    "pause",
    "stop task",
)

_ONNX_LOCK = threading.Lock()
_CACHED_RECOGNIZER: Any = None
_CACHED_ENGINE: str = ""
_LAST_USED_AT: float = 0.0


def _default_models_root() -> Path:
    raw = (os.environ.get("NEXUS_STT_MODEL_DIR") or "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[4] / "personal" / "models" / "stt"


def _find_subdir(root: Path, candidates: tuple[str, ...]) -> Optional[Path]:
    if not root.exists():
        return None
    for name in candidates:
        p = root / name
        if p.is_dir():
            return p
    return None


def detect_onnx_stt_models(model_dir: Optional[Path] = None) -> Dict[str, Any]:
    root = model_dir or _default_models_root()
    parakeet_dir = _find_subdir(
        root,
        ("sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8", "parakeet-tdt-0.6b-v2-int8"),
    )
    moonshine_base_dir = _find_subdir(
        root,
        ("sherpa-onnx-moonshine-base-en-int8", "moonshine-base-en-int8"),
    )
    moonshine_tiny_dir = _find_subdir(
        root,
        ("sherpa-onnx-moonshine-tiny-en-int8", "moonshine-tiny-en-int8"),
    )
    has_sherpa = importlib.util.find_spec("sherpa_onnx") is not None
    return {
        "sherpa_onnx_installed": has_sherpa,
        "parakeet_ready": bool(has_sherpa and parakeet_dir and (parakeet_dir / "encoder.int8.onnx").exists()),
        "moonshine_base_ready": bool(
            has_sherpa and moonshine_base_dir and (moonshine_base_dir / "encode.int8.onnx").exists()
        ),
        "moonshine_tiny_ready": bool(
            has_sherpa and moonshine_tiny_dir and (moonshine_tiny_dir / "encode.int8.onnx").exists()
        ),
        "parakeet_dir": str(parakeet_dir) if parakeet_dir else "",
        "moonshine_dir": str(moonshine_base_dir or moonshine_tiny_dir) if (moonshine_base_dir or moonshine_tiny_dir) else "",
        "models_root": str(root),
        "vram_mb": 0,
    }


def _build_recognizer(engine: str, model_dir: Optional[Path], num_threads: int) -> tuple[Any, str]:
    import sherpa_onnx  # type: ignore

    info = detect_onnx_stt_models(model_dir)
    threads = max(1, min(6, int(num_threads)))
    if engine == "parakeet" and info["parakeet_ready"]:
        d = Path(info["parakeet_dir"])
        rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"),
            decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"),
            tokens=str(d / "tokens.txt"),
            num_threads=threads,
            provider="cpu",
            model_type="nemo_transducer",
        )
        return rec, "parakeet-tdt-0.6b-v2-cpu-int8"
    if engine == "moonshine" and (info["moonshine_base_ready"] or info["moonshine_tiny_ready"]):
        d = Path(info["moonshine_dir"])
        variant = "base" if info["moonshine_base_ready"] else "tiny"
        rec = sherpa_onnx.OfflineRecognizer.from_moonshine(
            preprocessor=str(d / "preprocess.onnx"),
            encoder=str(d / "encode.int8.onnx"),
            uncached_decoder=str(d / "uncached_decode.int8.onnx"),
            cached_decoder=str(d / "cached_decode.int8.onnx"),
            tokens=str(d / "tokens.txt"),
            num_threads=threads,
            provider="cpu",
        )
        return rec, f"moonshine-{variant}-en-cpu-int8"
    raise FileNotFoundError(f"ONNX STT engine '{engine}' is not installed/cached.")


def transcribe_onnx_english(
    audio_np: Any,
    *,
    engine: str = "auto",
    model_dir: Optional[Path] = None,
    num_threads: int = 6,
) -> Optional[Dict[str, Any]]:
    """Run variable-length English-only CPU `int8` STT via `sherpa-onnx`, or return `None`."""
    global _CACHED_RECOGNIZER, _CACHED_ENGINE, _LAST_USED_AT
    info = detect_onnx_stt_models(model_dir)
    if not info["sherpa_onnx_installed"]:
        return None

    chosen = ""
    if engine in {"auto", "parakeet"} and info["parakeet_ready"]:
        chosen = "parakeet"
    elif engine in {"auto", "moonshine"} and (info["moonshine_base_ready"] or info["moonshine_tiny_ready"]):
        chosen = "moonshine"
    if not chosen:
        return None

    t0 = time.perf_counter()
    try:
        with _ONNX_LOCK:
            if _CACHED_RECOGNIZER is None or not _CACHED_ENGINE.startswith(chosen):
                _CACHED_RECOGNIZER, _CACHED_ENGINE = _build_recognizer(chosen, model_dir, num_threads)
            rec = _CACHED_RECOGNIZER
            label = _CACHED_ENGINE
        stream = rec.create_stream()
        stream.accept_waveform(16000, audio_np)
        rec.decode_stream(stream)
        text = str(getattr(stream.result, "text", "") or "").strip()
        _LAST_USED_AT = time.monotonic()
        return {
            "text": text,
            "engine": label,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "vram_mb": 0,
        }
    except Exception:
        return None


def unload_onnx_stt(only_if_idle_sec: float = 0.0) -> bool:
    """Release cached ONNX STT recognizer to free CPU RAM."""
    global _CACHED_RECOGNIZER, _CACHED_ENGINE, _LAST_USED_AT
    with _ONNX_LOCK:
        if _CACHED_RECOGNIZER is None:
            return False
        if only_if_idle_sec > 0 and _LAST_USED_AT > 0:
            if (time.monotonic() - _LAST_USED_AT) < only_if_idle_sec:
                return False
        _CACHED_RECOGNIZER = None
        _CACHED_ENGINE = ""
        _LAST_USED_AT = 0.0
    gc.collect()
    return True
