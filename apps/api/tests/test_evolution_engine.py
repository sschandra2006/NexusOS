from __future__ import annotations

"""
Phase 2 tests: 4-Loop Self-Evolution Engine (Recipe Cache, UCB1, Mistake Memory, Redacted Queue).
"""

import json
from pathlib import Path

from app.evolution.engine import EvolutionEngine


def test_recipe_cache_hit_and_invalidation(tmp_path: Path):
    ev = EvolutionEngine(tmp_path)
    plan = {"mode": "delegate", "target": "rea", "task": "research cuda kernels"}
    ev.cache_recipe("Ask REA to research CUDA kernels!", plan, latency_ms=520.0)
    assert ev.lookup_recipe("ask rea to research cuda kernels") == plan

    ev.record_recipe_failure("ask rea to research cuda kernels")
    assert ev.lookup_recipe("ask rea to research cuda kernels") is not None
    ev.record_recipe_failure("ask rea to research cuda kernels")
    # Invalidated cleanly after 2 failures
    assert ev.lookup_recipe("ask rea to research cuda kernels") is None


def test_ucb1_backend_selection_and_risk_guard(tmp_path: Path):
    ev = EvolutionEngine(tmp_path)
    for _ in range(5):
        ev.record_outcome(task_kind="web_fetch", backend="blood_browser", ok=True, latency_ms=150, ram_mb=29)
        ev.record_outcome(task_kind="web_fetch", backend="chrome_cdp", ok=True, latency_ms=1800, ram_mb=550)
    assert ev.select_backend("web_fetch", ["chrome_cdp", "blood_browser"], explore=False) == "blood_browser"

    # Risky print tasks must NEVER explore untried backends!
    ev.record_outcome(task_kind="print_pdf", backend="ctrl_p", ok=True, latency_ms=300, ram_mb=10)
    assert ev.select_backend("print_pdf", ["ctrl_p", "unknown_spooler"], explore=True) == "ctrl_p"


def test_mistake_memory_and_redacted_evolution_queue(tmp_path: Path):
    ev = EvolutionEngine(tmp_path)
    ev.record_mistake("hide chrome", "closed window instead of minimizing", "use window_manage(action='minimize')")
    assert "minimize" in (ev.lookup_mistake_hint("Hide Chrome!") or "")

    ev.enqueue_training_correction(
        "send key sk-1234567890abcdef1234 to chatgpt",
        {"mode": "once"},
        {"mode": "delegate", "target": "chatgpt", "task": "debug password=mysecret"},
    )
    assert ev.pending_refresh_count() == 1
    raw = (tmp_path / "training" / "evolution_queue.jsonl").read_text(encoding="utf-8")
    assert "sk-123456" not in raw and "mysecret" not in raw
    parsed = json.loads(raw.splitlines()[0])
    assert parsed["command"] and "[REDACTED_SECRET]" in parsed["command"]
