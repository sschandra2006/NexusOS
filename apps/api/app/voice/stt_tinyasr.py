from __future__ import annotations

"""
L1 Optional TinyASR (`en`, INT4) Local CPU Adapter (~35 MiB disk, ~50-120 MB RAM, 0 MiB VRAM).

Supports:
1. Community Python package `tinyasr` / `tinyasr-kit` when installed.
2. Compiled Rust CLI binary at `vendor/tinyasr/tinyasr.exe` (`dkaraush/tinyasr`).
Gracefully returns `None` if neither is present so `stt.py` falls back cleanly to
`faster-whisper-base` without breaking startup or tests.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_TINYASR_BIN = REPO_ROOT / "vendor" / "tinyasr" / "tinyasr.exe"
DEFAULT_MODEL_DIR = REPO_ROOT / "personal" / "models" / "stt" / "tinyasr-en"


def detect_tinyasr() -> Dict[str, Any]:
    has_pkg = importlib.util.find_spec("tinyasr") is not None
    bin_raw = (os.environ.get("NEXUS_TINYASR_BIN") or "").strip()
    bin_path = Path(bin_raw) if bin_raw else (DEFAULT_TINYASR_BIN if DEFAULT_TINYASR_BIN.exists() else None)
    if bin_path is None:
        on_path = shutil.which("tinyasr") or shutil.which("tinyasr.exe")
        bin_path = Path(on_path) if on_path else None
    model_ready = DEFAULT_MODEL_DIR.exists() and any(DEFAULT_MODEL_DIR.iterdir())
    return {
        "python_pkg_installed": has_pkg,
        "cli_binary": str(bin_path) if bin_path and bin_path.exists() else "",
        "model_dir": str(DEFAULT_MODEL_DIR),
        "model_ready": model_ready,
        "ready": bool(has_pkg or (bin_path and bin_path.exists() and model_ready)),
        "vram_mb": 0,
    }


def _write_temp_wav(audio_np: Any, sample_rate: int = 16000) -> str:
    import numpy as np  # type: ignore

    pcm16 = np.clip(audio_np * 32767.0, -32768, 32767).astype(np.int16)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
        tmp_path = tmp.name
    with wave.open(tmp_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return tmp_path


def transcribe_tinyasr_english(audio_np: Any, *, num_threads: int = 4) -> Optional[Dict[str, Any]]:
    """Transcribe 16 kHz mono float32 audio with TinyASR (`en`), or return `None` if unavailable."""
    info = detect_tinyasr()
    if not info["ready"]:
        return None

    t0 = time.perf_counter()
    wav_path = ""
    try:
        wav_path = _write_temp_wav(audio_np)
        if info["python_pkg_installed"]:
            from tinyasr import Model  # type: ignore

            model = Model("en", threads=max(1, min(6, int(num_threads))))
            res = model.transcribe(wav_path, language="en")
            text = str(getattr(res, "text", "") or "").strip()
            return {
                "text": text,
                "engine": "tinyasr-en-int4-py",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "vram_mb": 0,
            }
        cli = info["cli_binary"]
        if cli:
            proc = subprocess.run(
                [cli, "transcribe", wav_path, "--model", "en", "--json"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                return {
                    "text": str(data.get("text") or "").strip(),
                    "engine": "tinyasr-en-int4-cli",
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "vram_mb": 0,
                }
    except Exception:
        return None
    finally:
        if wav_path:
            try:
                Path(wav_path).unlink(missing_ok=True)
            except Exception:
                pass
    return None
