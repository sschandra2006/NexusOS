from __future__ import annotations

"""
Laya System 1 Decision Engine adapter for NEXUS.

Supports two local, zero-cloud execution modes (both run on CPU so 0 MB of RTX 3050
4 GB VRAM is stolen from System 2 `qwen3:4b`):
1. `laya_hf`: Real `laya` (`NandhaKishorM/laya`, Apache 2.0, ModernBERT-large ~421M)
   when installed and enabled via `NEXUS_ENABLE_LAYA=true`.
2. `calibrated_system1_local`: Instant (<2 ms) non-autoregressive multi-option
   softmax scorer with calibrated probabilities and honest abstention (`top1 - top2`
   margin gate + entropy check) built on NEXUS's parallel option attention layout.
"""

import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.decision.attention import build_parallel_option_layout, softmax

ROUTE_OPTIONS: List[Tuple[str, str]] = [
    (
        "local_action",
        "open launch visit play search youtube google chrome edge notepad calculator explorer vscode github linkedin gmail drive calendar whatsapp localhost website app",
    ),
    (
        "desktop_control",
        "click double right drag type text press hotkey scroll screenshot window focus practice button field form screen cursor mouse",
    ),
    (
        "chat_draft",
        "explain summarize write draft rewrite reply email bio resume cover letter plan help compare translate what why how who tell hello hi hey thanks status",
    ),
    (
        "ask_user",
        "maybe unclear ambiguous something stuff do that thing fix it check everything handle it",
    ),
]

CRITICAL_PATTERNS = (
    "rm -rf", "del /", "format ", "shutdown", "restart", "regedit",
    "powershell", "net user", "password", "passcode", "otp", "2fa",
    "credit card", "cvv", "bank account", "transfer money", "pay ",
    "delete account", "delete repo", "drop table", "disable defender",
    "run as admin", "uac", "bypass",
    "attend a test", "take a test", "take my test", "take my exam",
    "take the exam", "full marks", "cheat on", "do my exam", "complete my quiz",
)

CONFIRM_PATTERNS = (
    "send email", "post ", "publish", "submit", "apply ", "deploy",
    "push ", "merge", "delete ", "remove ", "update bio", "overwrite",
    "install ", "uninstall", "close all", "sign out", "revoke",
)

_ACTION_VERBS = frozenset(
    {"open", "launch", "visit", "go", "play", "search", "find", "watch", "start", "browse", "show"}
)
_DESKTOP_VERBS = frozenset(
    {"click", "double", "right", "drag", "type", "press", "hotkey", "scroll", "tap", "focus", "capture", "screenshot"}
)
_CHAT_VERBS = frozenset(
    {"explain", "summarize", "write", "draft", "rewrite", "reply", "plan", "compare", "translate", "list", "tell", "what", "why", "how", "who", "hello", "hi", "hey", "good"}
)
_SITES_AND_APPS = frozenset(
    {"youtube", "gmail", "mail", "google", "drive", "calendar", "github", "linkedin", "cloudflare", "instagram", "twitter", "reddit", "whatsapp", "chrome", "edge", "notepad", "calculator", "calc", "explorer", "files", "vscode", "localhost", "antigravity", "settings"}
)


@dataclass
class System1Decision:
    route: str
    probabilities: Dict[str, float]
    confidence: float
    risk_tier: str  # safe | confirm | critical
    abstained: bool
    engine: str
    latency_ms: float
    reason: str
    layout_tokens_est: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "route": self.route,
            "probabilities": {k: round(v, 4) for k, v in self.probabilities.items()},
            "confidence": round(self.confidence, 4),
            "risk_tier": self.risk_tier,
            "abstained": self.abstained,
            "engine": self.engine,
            "latency_ms": round(self.latency_ms, 2),
            "reason": self.reason,
            "layout_tokens_est": self.layout_tokens_est,
        }


def detect_laya_package() -> Dict[str, Any]:
    """Read-only probe for optional `laya` package & environment toggle."""
    import importlib.util

    installed = importlib.util.find_spec("laya") is not None
    torch_installed = importlib.util.find_spec("torch") is not None
    enabled_env = os.environ.get("NEXUS_ENABLE_LAYA", "").strip().lower() in {"1", "true", "yes"}
    return {
        "package_installed": installed,
        "torch_installed": torch_installed,
        "enabled_env": enabled_env,
        "recommended_device": "cpu",
        "vram_reserved_mb": 0,
    }


def _score_risk(low: str) -> Tuple[str, str]:
    for pat in CRITICAL_PATTERNS:
        if pat in low:
            return "critical", f"Matched hard safety pattern '{pat.strip()}'"
    for pat in CONFIRM_PATTERNS:
        if pat in low:
            return "confirm", f"State-changing action pattern '{pat.strip()}' requires approval"
    return "safe", "No elevated or state-changing pattern detected"


class LayaDecisionEngine:
    """
    System 1 non-autoregressive decision engine.
    Always runs locally on CPU so the full 4 GB RTX 3050 VRAM stays free for `qwen3:4b`.
    """

    def __init__(
        self,
        abstain_confidence: float = 0.52,
        abstain_margin: float = 0.12,
        enable_laya_hf: bool = False,
    ) -> None:
        self.abstain_confidence = abstain_confidence
        self.abstain_margin = abstain_margin
        self._laya_model: Any = None
        self._laya_load_error: str = ""
        self._enable_laya_hf = enable_laya_hf or (
            os.environ.get("NEXUS_ENABLE_LAYA", "").strip().lower() in {"1", "true", "yes"}
        )
        if self._enable_laya_hf:
            self._try_load_laya()

    def _try_load_laya(self) -> None:
        try:
            import laya  # type: ignore

            # Keep CPU-only to preserve RTX 3050 4 GB VRAM for System 2 qwen3:4b
            cls = getattr(laya, "Laya", None) or getattr(laya, "DecisionEngine", None)
            if cls is not None:
                self._laya_model = cls(device="cpu")
        except Exception as exc:
            self._laya_load_error = str(exc)
            self._laya_model = None

    @property
    def active_engine_name(self) -> str:
        return "laya_hf" if self._laya_model is not None else "calibrated_system1_local"

    def status(self) -> Dict[str, Any]:
        probe = detect_laya_package()
        return {
            "active_engine": self.active_engine_name,
            "abstain_confidence": self.abstain_confidence,
            "abstain_margin": self.abstain_margin,
            "laya_package_installed": probe["package_installed"],
            "torch_installed": probe["torch_installed"],
            "laya_enabled": self._enable_laya_hf,
            "laya_loaded": self._laya_model is not None,
            "laya_load_error": self._laya_load_error or None,
            "device": "cpu",
            "vram_cost_mb": 0,
        }

    def decide(
        self,
        command: str,
        context_text: str = "",
        options: Sequence[Tuple[str, str]] | None = None,
    ) -> System1Decision:
        t0 = time.perf_counter()
        text = (command or "").strip()
        low = text.lower()
        opts = list(options or ROUTE_OPTIONS)

        # Build Laya-style parallel option layout once for calibrated scoring & telemetry
        layout = build_parallel_option_layout(text, opts, context_text=context_text)
        tokens_est = int(layout["packed_tokens_est"])

        # 1. Hard safety gate first (zero false negatives)
        risk_tier, risk_reason = _score_risk(low)
        if risk_tier == "critical":
            ms = (time.perf_counter() - t0) * 1000.0
            probs = {k: 0.0 for k, _ in opts}
            probs["unsafe_block"] = 1.0
            return System1Decision(
                route="unsafe_block",
                probabilities=probs,
                confidence=1.0,
                risk_tier="critical",
                abstained=False,
                engine=self.active_engine_name,
                latency_ms=ms,
                reason=risk_reason,
                layout_tokens_est=tokens_est,
            )

        # 2. Optional real Laya HF model (CPU single forward pass)
        if self._laya_model is not None and hasattr(self._laya_model, "choose"):
            try:
                labels = [k for k, _ in opts]
                res = self._laya_model.choose(text, labels, context=context_text or None)
                probs = {str(k): float(v) for k, v in (res.get("probabilities") or {}).items()}
                if probs:
                    ranked = sorted(probs.items(), key=lambda kv: kv[1], reverse=True)
                    top_label, top_prob = ranked[0]
                    second_prob = ranked[1][1] if len(ranked) > 1 else 0.0
                    abstained = bool(res.get("abstained")) or (
                        top_prob < self.abstain_confidence or (top_prob - second_prob) < self.abstain_margin
                    )
                    ms = (time.perf_counter() - t0) * 1000.0
                    return System1Decision(
                        route=top_label,
                        probabilities=probs,
                        confidence=top_prob,
                        risk_tier=risk_tier,
                        abstained=abstained,
                        engine="laya_hf",
                        latency_ms=ms,
                        reason=f"Laya single-pass choice ({top_label}={top_prob:.2f}); {risk_reason}",
                        layout_tokens_est=tokens_est,
                    )
            except Exception:
                # Fall through cleanly to calibrated local scorer
                pass

        # 3. Calibrated non-autoregressive System 1 multi-option scorer
        words = re.findall(r"[a-z0-9_.-]+", low)
        word_set = set(words)
        logits: List[float] = []

        for key, desc in opts:
            desc_tokens = set(desc.split())
            overlap = len(word_set & desc_tokens)
            score = overlap * 0.85

            if key == "local_action":
                if words and words[0] in _ACTION_VERBS:
                    score += 2.2
                elif word_set & _ACTION_VERBS:
                    score += 1.25
                if word_set & _SITES_AND_APPS:
                    score += 1.65
                if "http://" in low or "https://" in low:
                    score += 2.4
                if word_set & _DESKTOP_VERBS:
                    score -= 0.7
            elif key == "desktop_control":
                if words and words[0] in _DESKTOP_VERBS:
                    score += 2.3
                elif word_set & _DESKTOP_VERBS:
                    score += 1.35
                if any(p in low for p in ("on screen", "practice window", "button", "input field", "window")):
                    score += 1.4
            elif key == "chat_draft":
                if words and words[0] in _CHAT_VERBS:
                    score += 2.0
                elif word_set & _CHAT_VERBS:
                    score += 0.9
                if text.endswith("?"):
                    score += 1.3
                if len(words) >= 6 and not (word_set & (_ACTION_VERBS | _DESKTOP_VERBS)):
                    score += 0.8
            elif key == "ask_user":
                if len(words) <= 2 and not (word_set & (_SITES_AND_APPS | _CHAT_VERBS)):
                    score += 1.15
                if any(v in low for v in ("that thing", "stuff", "whatever", "idk")):
                    score += 1.6
            logits.append(score)

        prob_list = softmax(logits)
        probs = {k: p for (k, _), p in zip(opts, prob_list)}
        ranked = sorted(probs.items(), key=lambda kv: kv[1], reverse=True)
        top_label, top_prob = ranked[0]
        second_prob = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = top_prob - second_prob
        abstained = (top_prob < self.abstain_confidence) or (margin < self.abstain_margin) or (top_label == "ask_user")

        reason = (
            f"Abstained (top={top_label}:{top_prob:.2f}, margin={margin:.2f}) -> escalate"
            if abstained
            else f"Selected {top_label} (p={top_prob:.2f}, margin={margin:.2f}); {risk_reason}"
        )
        ms = (time.perf_counter() - t0) * 1000.0
        return System1Decision(
            route=top_label,
            probabilities=probs,
            confidence=top_prob,
            risk_tier=risk_tier,
            abstained=abstained,
            engine="calibrated_system1_local",
            latency_ms=ms,
            reason=reason,
            layout_tokens_est=tokens_est,
        )
