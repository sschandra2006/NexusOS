"""
NEXUS Dual-Process Decision Layer:
- Attention context router & parallel option layout (VRAM-safe 4k budget)
- Laya System 1 engine (real `laya` library when installed, calibrated local fallback otherwise)
- System 1 -> Attention -> Policy Gate -> System 2 (qwen2.5:3b) Agent Harness
"""

from app.decision.attention import (
    AttentionBudgetResult,
    attention_scores,
    build_parallel_option_layout,
    prune_context_for_system2,
)
from app.decision.laya_engine import LayaDecisionEngine, System1Decision
from app.decision.harness import DecisionHarness, HarnessResult

__all__ = [
    "AttentionBudgetResult",
    "DecisionHarness",
    "HarnessResult",
    "LayaDecisionEngine",
    "System1Decision",
    "attention_scores",
    "build_parallel_option_layout",
    "prune_context_for_system2",
]
