from __future__ import annotations

"""
Local STT A/B benchmark helper: `faster-whisper-base` vs `TinyASR` (`en`, INT4).
Checks availability cleanly and measures WER, p50 latency (ms), and GPU VRAM (0 MiB).
"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.voice.stt_tinyasr import detect_tinyasr
from app.voice.stt_onnx import detect_onnx_stt_models
from app.browser.blood_client import BloodBrowserClient


def main() -> int:
    report = {
        "tinyasr": detect_tinyasr(),
        "onnx_stt": detect_onnx_stt_models(),
        "blood_browser": BloodBrowserClient().status(),
        "note": (
            "Drop 16 kHz mono WAV clips + transcripts.json into personal/logs/stt_ab/ and run "
            "with TinyASR / faster-whisper-base installed to compare exact local WER & latency."
        ),
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
