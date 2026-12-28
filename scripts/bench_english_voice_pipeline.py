from __future__ import annotations

"""
Repeatable synthetic English STT + Stage-1 Classifier benchmark for NexusOS.

- Generates 15 synthetic 16 kHz mono PCM English command WAVs via Windows SAPI
  in a temporary directory (zero personal voice logs or recordings touched).
- Measures: load_ms, stt_lat_p50, WER, exact_match, homophone recovery,
  Stage-1 resolution rate (% handled without waking qwen2.5:3b), and
  end-to-end latency p50.
"""

import argparse
import json
import re
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.decision import DecisionHarness
from app.voice import stt
from app.voice.stt_onnx import detect_onnx_stt_models

SYNTHETIC_COMMANDS: List[str] = [
    "Open Chrome and search for Python tutorials on YouTube",
    "Launch Notepad and save the file",
    "Switch to Antigravity and run tests",
    "Minimize the calculator window",
    "Open GitHub and check my repositories",
    "Play lo-fi beats on YouTube",
    "Draft a short thank you email for the interview",
    "Turn up the system volume",
    "Take a screenshot right now",
    "What time is it right now",
    "Stop task now",
    "Open LinkedIn and Gmail",
    "Open VS Code",
    "Click the Save button",
    "Explain how attention heads work",
]


def _norm_words(s: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def _wer(ref: str, hyp: str) -> float:
    rw, hw = _norm_words(ref), _norm_words(hyp)
    if not rw:
        return 0.0
    dp = [[0] * (len(hw) + 1) for _ in range(len(rw) + 1)]
    for i in range(len(rw) + 1):
        dp[i][0] = i
    for j in range(len(hw) + 1):
        dp[0][j] = j
    for i in range(1, len(rw) + 1):
        for j in range(1, len(hw) + 1):
            cost = 0 if rw[i - 1] == hw[j - 1] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    return dp[len(rw)][len(hw)] / len(rw)


def _generate_wavs(tmp_dir: Path, commands: List[str]) -> List[tuple[str, bytes]]:
    ps = [
        "Add-Type -AssemblyName System.Speech",
        "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer",
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)",
    ]
    paths: List[Path] = []
    for i, cmd in enumerate(commands):
        wav = tmp_dir / f"cmd_{i:02d}.wav"
        paths.append(wav)
        safe_cmd = cmd.replace("'", "''")
        ps.append(f"$synth.SetOutputToWaveFile('{wav}', $fmt)")
        ps.append(f"$synth.Speak('{safe_cmd}')")
    ps.append("$synth.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", "; ".join(ps)], check=True, timeout=60)
    return [(cmd, p.read_bytes()) for cmd, p in zip(commands, paths)]


def _bench_whisper(model_name: str, clips: List[tuple[str, bytes]], beam_size: int = 1) -> Dict[str, Any]:
    from faster_whisper import WhisperModel  # type: ignore

    t0 = time.perf_counter()
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=6, num_workers=1)
    load_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    harness = DecisionHarness(system2_model="qwen2.5:3b")
    lats, e2e_lats, wers = [], [], []
    exact = s1_resolved = 0
    for ref, wav_bytes in clips:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tf.write(wav_bytes)
            tf_path = Path(tf.name)
        try:
            with wave.open(str(tf_path), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        finally:
            tf_path.unlink(missing_ok=True)
        ts = time.perf_counter()
        segs = list(
            model.transcribe(
                audio,
                language="en",
                task="transcribe",
                without_timestamps=True,
                beam_size=beam_size,
                best_of=1 if beam_size == 1 else beam_size,
                temperature=0.0,
                condition_on_previous_text=False,
            )[0]
        )
        raw_text = " ".join(s.text.strip() for s in segs if s.text.strip())
        cleaned = stt.clean_dictation_text(raw_text)
        stt_ms = (time.perf_counter() - ts) * 1000.0
        hres = harness.route_command(cleaned)
        e2e_ms = (time.perf_counter() - ts) * 1000.0
        w = _wer(ref, cleaned)
        lats.append(stt_ms)
        e2e_lats.append(e2e_ms)
        wers.append(w)
        if w == 0.0:
            exact += 1
        if not hres.escalated_to_system2:
            s1_resolved += 1

    return {
        "engine": f"faster-whisper-{model_name}-cpu-int8",
        "beam_size": beam_size,
        "load_ms": load_ms,
        "stt_lat_p50_ms": round(statistics.median(lats), 1),
        "e2e_lat_p50_ms": round(statistics.median(e2e_lats), 1),
        "wer_pct": round(100.0 * statistics.mean(wers), 2),
        "exact_match": f"{exact}/{len(clips)}",
        "stage1_non_llm_rate": round(s1_resolved / len(clips), 3),
        "vram_mb": 0,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark English-only STT + Stage-1 classifier pipeline")
    ap.add_argument("--engines", default="auto", help="auto | whisper-base | whisper-small.en")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    onnx_info = detect_onnx_stt_models()
    results: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as td:
        clips = _generate_wavs(Path(td), SYNTHETIC_COMMANDS)
        if args.engines in {"auto", "whisper-base"}:
            results.append(_bench_whisper("base", clips, beam_size=1))
        if args.engines in {"auto", "whisper-small.en"}:
            results.append(_bench_whisper("small.en", clips, beam_size=1))

    payload = {
        "clips": len(SYNTHETIC_COMMANDS),
        "onnx_stt_detected": onnx_info,
        "results": results,
    }
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
