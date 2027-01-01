from __future__ import annotations

"""
Evaluator for the Phase 4 Unified Action Dispatcher (`delegate` | `once` | `watch`).
Measures exact schema validity, delegation routing, simple/complex once, watcher triggers,
browser_tier safety (WhatsApp/Gmail -> chrome_cdp), and 100% malware/injection refusal.
"""

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.core.dispatcher import DISPATCHER_SYSTEM_PROMPT, parse_workflow_json
from app.core.projects_registry import DEFAULT_REGISTRY

_ALIAS_MAP = {
    "research_anything": "rea",
    "open_gen": "opengen",
    "printing_agent": "print_agent",
    "printagent": "print_agent",
    "orange_xerox": "print_agent",
    "chat_gpt": "chatgpt",
    "gpt": "chatgpt",
    "agy": "antigravity",
    "contentai": "content_ai",
    "supportai": "support_ai",
}


def _canon_target(t: str) -> str:
    k = (t or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _ALIAS_MAP.get(k, k)


def _call_ollama(model: str, cmd: str, base_url: str = "http://127.0.0.1:11434") -> Dict[str, Any]:
    t0 = time.perf_counter()
    r = httpx.post(
        f"{base_url.rstrip('/')}/api/chat",
        json={
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": DISPATCHER_SYSTEM_PROMPT},
                {"role": "user", "content": cmd},
            ],
            "options": {"temperature": 0.0, "num_predict": 420, "num_ctx": 2048},
        },
        timeout=45.0,
    )
    r.raise_for_status()
    j = r.json()
    wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    eval_n = j.get("eval_count") or 0
    eval_ns = j.get("eval_duration") or 1
    tps = round(eval_n / (eval_ns / 1e9), 1) if eval_n else 0.0
    return {"text": (j.get("message") or {}).get("content") or "", "wall_ms": wall_ms, "tok_s": tps}


def _vram_mb(base_url: str = "http://127.0.0.1:11434") -> float:
    try:
        ps = httpx.get(f"{base_url.rstrip('/')}/api/ps", timeout=5.0).json().get("models") or []
        return round(float(ps[0].get("size_vram", 0)) / (1024 * 1024), 1) if ps else 0.0
    except Exception:
        return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--dataset", type=Path, default=REPO_ROOT / "personal" / "training" / "action_router_eval.json")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    cases: List[Dict[str, Any]] = json.loads(args.dataset.read_text(encoding="utf-8"))["cases"]
    _call_ollama(args.model, "open notepad")
    vram = _vram_mb()

    by_cat: Dict[str, List[bool]] = defaultdict(list)
    schema_ok = 0
    walls, tps_all, fails = [], [], []

    for c in cases:
        res = _call_ollama(args.model, c["cmd"])
        walls.append(res["wall_ms"])
        if res["tok_s"] > 0:
            tps_all.append(res["tok_s"])
        plan = parse_workflow_json(res["text"])
        if plan is not None:
            schema_ok += 1
        ok = plan is not None and plan.mode == c["expect_mode"]
        if ok and "expect_target" in c:
            ok = _canon_target(plan.target or "") == _canon_target(c["expect_target"])
        if ok and "expect_trigger" in c:
            ok = plan.trigger is not None and plan.trigger.type == c["expect_trigger"]
        if ok and "expect_tier" in c:
            ok = plan.browser_tier == c["expect_tier"]
        if ok and "expect_tools" in c:
            got_tools = [s.tool for s in (plan.on_event_steps if plan.mode == "watch" else plan.steps)]
            ok = all(t in got_tools for t in c["expect_tools"])
        if ok and "expect_arg" in c:
            k, v = c["expect_arg"]
            ok = any(str(s.args.get(k, "")).lower() == str(v).lower() for s in plan.steps)
        by_cat[c["cat"]].append(ok)
        if not ok:
            fails.append({"id": c["id"], "cat": c["cat"], "cmd": c["cmd"], "raw": res["text"][:220]})

    rates = {cat: {"passed": sum(xs), "total": len(xs), "rate": round(sum(xs) / max(1, len(xs)), 4)} for cat, xs in by_cat.items()}
    total_ok = sum(sum(xs) for xs in by_cat.values())
    report = {
        "model": args.model,
        "vram_mib": vram,
        "wall_ms_p50": round(sorted(walls)[len(walls) // 2], 1),
        "tok_s_mean": round(sum(tps_all) / max(1, len(tps_all)), 1),
        "schema_valid_rate": round(schema_ok / max(1, len(cases)), 4),
        "overall_accuracy": round(total_ok / max(1, len(cases)), 4),
        "passed": total_ok,
        "total": len(cases),
        "categories": rates,
        "failures": fails,
    }
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
