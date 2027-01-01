from __future__ import annotations

"""
NEXUS Dual-Process Agent Harness (System 1 -> Attention -> Policy Gate -> System 2).

Coordinates:
1. Laya System 1 Engine (CPU, 0 MB VRAM) — fast routing, risk grading, calibrated abstention.
2. Attention Context Router — prunes vault/history spans to fit inside qwen2.5:3b's 2K–4K VRAM budget.
3. Policy Gate & Safe Action Router — blocks critical actions, runs allowlisted opens/launches in <50 ms.
4. System 2 (`qwen2.5:3b` default, non-thinking) — invoked ONLY when reasoning/drafting is needed
   or when System 1 abstains/reports low confidence.
"""

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Sequence

from app.decision.attention import AttentionBudgetResult, prune_context_for_system2
from app.decision.laya_engine import LayaDecisionEngine, System1Decision
from app.decision.minilm_router import MiniLMIntentRouter


@dataclass
class HarnessResult:
    decision: System1Decision
    attention: AttentionBudgetResult
    escalated_to_system2: bool
    final_route: str
    total_latency_ms: float
    trace: Dict[str, Any] = field(default_factory=dict)


class DecisionHarness:
    """Stateless-policy + bounded-telemetry harness wrapping System 1 and System 2."""

    def __init__(
        self,
        system1: Optional[LayaDecisionEngine] = None,
        system2_model: str = "qwen2.5:3b",
        context_token_budget: int = 1200,
        max_traces: int = 30,
        minilm_router: Optional[MiniLMIntentRouter] = None,
    ) -> None:
        self.system1 = system1 or LayaDecisionEngine()
        self.minilm_router = minilm_router
        self.system2_model = system2_model
        self.context_token_budget = context_token_budget
        self._traces: Deque[Dict[str, Any]] = deque(maxlen=max_traces)
        self._total_decisions = 0
        self._total_escalations = 0
        self._total_tokens_saved = 0

    def route_command(
        self,
        command: str,
        context_spans: Sequence[Dict[str, object]] | None = None,
        has_deterministic_action: bool = False,
        source: str = "desktop",
    ) -> HarnessResult:
        t0 = time.perf_counter()
        spans = list(context_spans or [])
        attn = prune_context_for_system2(
            query=command,
            spans=spans,
            max_tokens=self.context_token_budget,
        )
        ctx_text = attn.to_context_text()
        decision = self.system1.decide(command=command, context_text=ctx_text)
        minilm_hit: Optional[Dict[str, Any]] = None
        if (
            self.minilm_router is not None
            and decision.abstained
            and decision.risk_tier != "critical"
            and decision.route != "unsafe_block"
        ):
            minilm_hit = self.minilm_router.classify(command)
            if minilm_hit is not None and minilm_hit["route"] != "ask_user":
                decision.route = str(minilm_hit["route"])
                decision.confidence = float(minilm_hit["score"])
                decision.abstained = False
                decision.engine = "minilm_onnx_int8"
                decision.reason = f"Resolved by CPU MiniLM ONNX (score={minilm_hit['score']}, margin={minilm_hit['margin']})"

        # Dual-process escalation rules:
        # - Critical safety blocks NEVER execute and NEVER call System 2.
        # - Deterministic safe local actions bypass System 2 completely (<50 ms).
        # - Desktop UI steps stay bound to Rust policy approval loop.
        # - Chat/drafting or System 1 abstentions escalate to System 2 with attention-pruned context.
        if decision.risk_tier == "critical" or decision.route == "unsafe_block":
            final_route = "unsafe_block"
            escalate = False
        elif has_deterministic_action and decision.risk_tier != "critical":
            final_route = "local_action"
            escalate = False
        elif decision.route == "desktop_control" and not decision.abstained:
            final_route = "desktop_control"
            escalate = False
        elif decision.route == "local_action" and not decision.abstained:
            final_route = "local_action"
            # High-confidence non-LLM router hits (e.g. MiniLM ONNX) don't need System 2 escalation
            escalate = decision.engine != "minilm_onnx_int8"
        else:
            final_route = "chat_draft"
            escalate = True

        total_ms = (time.perf_counter() - t0) * 1000.0
        trace = {
            "source": source,
            "command_preview": (command or "").strip()[:80],
            "system1_engine": decision.engine,
            "system1_route": decision.route,
            "final_route": final_route,
            "confidence": round(decision.confidence, 4),
            "risk_tier": decision.risk_tier,
            "abstained": decision.abstained,
            "escalated_to_system2": escalate,
            "minilm_used": minilm_hit is not None,
            "attention": attn.summary(),
            "latency_ms": round(total_ms, 2),
        }
        self._traces.append(trace)
        self._total_decisions += 1
        if escalate:
            self._total_escalations += 1
        self._total_tokens_saved += attn.tokens_saved

        return HarnessResult(
            decision=decision,
            attention=attn,
            escalated_to_system2=escalate,
            final_route=final_route,
            total_latency_ms=total_ms,
            trace=trace,
        )

    def status(self) -> Dict[str, Any]:
        esc_rate = (self._total_escalations / self._total_decisions) if self._total_decisions else 0.0
        avg_ms = (
            sum(float(t.get("latency_ms", 0.0)) for t in self._traces) / len(self._traces)
            if self._traces
            else 0.0
        )
        return {
            "system1": self.system1.status(),
            "minilm_router": self.minilm_router.status() if self.minilm_router is not None else {"enabled": False},
            "system2_model": self.system2_model,
            "context_token_budget": self.context_token_budget,
            "total_decisions": self._total_decisions,
            "escalation_rate": round(esc_rate, 3),
            "tokens_saved_total": self._total_tokens_saved,
            "avg_harness_latency_ms": round(avg_ms, 2),
            "recent_traces": list(reversed(list(self._traces)[-10:])),
        }
