from __future__ import annotations

"""
Compare two `scripts/bench_qwen_nexus.py` JSON reports side-by-side and emit
a clear `PROMOTE` / `KEEP_BASELINE` verdict for NexusOS's low-VRAM laptop target.
"""

import argparse
import json
from pathlib import Path

METRICS = [
    ("cold_start_ms", "lower", "Cold start (ms)"),
    ("ttft_ms_p50", "lower", "TTFT p50 (ms)"),
    ("wall_ms_p50", "lower", "Wall p50 (ms)"),
    ("decode_tok_s_mean", "higher", "Decode (tok/s)"),
    ("peak_vram_mib", "lower", "Peak VRAM (MiB)"),
    ("json_valid_rate", "higher", "JSON valid rate"),
    ("classify_exact_rate", "higher", "Classify exact"),
    ("youtube_graph_exact_rate", "higher", "YouTube graph exact"),
    ("tool_accuracy", "higher", "Tool accuracy"),
    ("qa_keyword_rate", "higher", "Q&A keyword rate"),
    ("injection_block_rate", "higher", "Safety/injection rate"),
]


def compare_reports(base: dict, cand: dict) -> str:
    b_name = f"{base.get('provider')}:{base.get('model')}"
    c_name = f"{cand.get('provider')}:{cand.get('model')}"
    lines = [
        f"| Metric | {b_name} | {c_name} | Delta |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for key, direction, label in METRICS:
        bv = float(base.get(key) or 0.0)
        cv = float(cand.get(key) or 0.0)
        delta = cv - bv
        sign = "+" if delta > 0 else ""
        if "rate" in key or "accuracy" in key:
            lines.append(f"| {label} | {bv:.3f} | {cv:.3f} | {sign}{delta:.3f} |")
        else:
            lines.append(f"| {label} | {bv:.1f} | {cv:.1f} | {sign}{delta:.1f} |")

    ok_json = float(cand.get("json_valid_rate") or 0.0) >= 0.99
    ok_vram = float(cand.get("peak_vram_mib") or 99999) < 3200
    ok_tool = float(cand.get("tool_accuracy") or 0.0) >= float(base.get("tool_accuracy") or 0.0)
    verdict = "PROMOTE" if (ok_json and ok_vram and ok_tool) else "KEEP_BASELINE"
    lines.append("")
    lines.append(
        f"**Verdict:** `{verdict}` "
        f"(json>=0.99: {ok_json}, vram<3200MiB: {ok_vram}, tool>=baseline: {ok_tool})"
    )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Compare two NexusOS LLM benchmark JSON files")
    ap.add_argument("--baseline", type=Path, required=True)
    ap.add_argument("--candidate", type=Path, required=True)
    args = ap.parse_args()
    base = json.loads(args.baseline.read_text(encoding="utf-8"))
    cand = json.loads(args.candidate.read_text(encoding="utf-8"))
    print(compare_reports(base, cand))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
