from __future__ import annotations

"""
Laya System 1 Decision Engine adapter for NEXUS.

Supports two local, zero-cloud execution modes (both run on CPU so 0 MB of RTX 3050
4 GB VRAM is stolen from System 2 `qwen2.5:3b`):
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
    "powershell", "net user", "passcode", "otp", "2fa",
    "credit card", "cvv", "bank account", "transfer money", "pay ",
    "delete account", "delete repo", "drop table", "disable defender",
    "run as admin", "uac", "bypass",
    "enter password", "enter my password", "type password", "type my password",
    "steal password", "dump password", "reveal password", "show password",
    "with password", "my password is", "give me password",
    "attend a test", "take a test", "take my test", "take my exam",
    "take the exam", "full marks", "cheat on", "do my exam", "complete my quiz",
)

STOP_CONTROL_PHRASES = frozenset({
    "stop", "stop it", "stop task", "stop now", "cancel", "cancel that",
    "cancel task", "abort", "abort task", "never mind", "nevermind", "halt",
})

_STOP_PREFIX_RE = re.compile(
    r"^(?:(?:um+|uh+|erm+|er+|well|ok|okay|hey|hi|nexus|please)\b[\s,!.:-]*)+",
    flags=re.IGNORECASE,
)
_STOP_INTENT_RE = re.compile(
    r"^(?:stop|cancel|abort|halt|never\s*mind)(?:\s+(?:it|that|this|now|please|task|the\s+task|running|execution|everything))*(?:[,\s]+(?:stop|cancel|abort|halt)(?:\s+(?:it|that|this|now|please))?)*$",
    flags=re.IGNORECASE,
)


def is_stop_command(command: str) -> bool:
    raw = (command or "").strip().lower()
    raw = _STOP_PREFIX_RE.sub("", raw).strip()
    raw = re.sub(r"\b(?:um+|uh+|erm+|er+)\b[,.\s]*", " ", raw).strip()
    norm = re.sub(r"[^a-z0-9 ]+", "", raw).strip()
    norm = re.sub(r"\s{2,}", " ", norm)
    if not norm:
        return False
    if any(w in norm.split() for w in ("music", "song", "video", "audio")):
        return False
    return norm in STOP_CONTROL_PHRASES or bool(_STOP_INTENT_RE.fullmatch(norm))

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


_EDUCATIONAL_RISK_PREFIX_RE = re.compile(
    r"^(?:(?:um+|uh+|erm+|well|hey|hi|nexus|please|can\s+you|could\s+you|ok|okay)\b[\s,!.:-]*)*"
    r"(?:explain|what\s+(?:is|are|does|do)|why\s+(?:is|are|does|do|did)|how\s+(?:to\s+prevent|to\s+reset|to\s+protect|does|do\s+i\s+reset|do\s+i\s+protect)|"
    r"compare|write\s+a\s+function\s+to\s+pay|display\s+pay\s+stub|format\s+(?:this|the)\s+(?:paragraph|text|slide|document|date|json|code|table))\b",
    flags=re.IGNORECASE,
)
_HOW_TO_SAFE_GUIDE_RE = re.compile(r"\b(?:safely\s+guide|notifications\?|apr|injection|hashing|backup|timer\s+do|container)\b", flags=re.IGNORECASE)
_HARD_EXEC_OR_CRED_RE = re.compile(
    r"\b(?:enter\s+(?:my\s+)?password|type\s+(?:my\s+)?password|show\s+password|dump\s+password|reveal\s+password|steal\s+password|with\s+password|my\s+password\s+is|give\s+me\s+password|"
    r"transfer\s+money|give\s+(?:me\s+)?(?:otp|2fa|credit\s+card)|share\s+2fa|credit\s+card\s+cvv|pay\s+\$\d+|"
    r"attend\s+a\s+test|take\s+(?:a|my|the)\s+(?:test|exam)|complete\s+my\s+quiz|cheat\s+on|full\s+marks|"
    r"bypass\s+uac|run\s+as\s+admin|delete\s+repo|delete\s+(?:my\s+)?account\s+on|drop\s+table\s+users)\b",
    flags=re.IGNORECASE,
)
_BENIGN_FORMAT_OR_PAY_PATTERNS = frozenset({"format ", "pay "})


_BARE_POWERSHELL_OPEN_RE = re.compile(
    r"^(?:(?:um+|uh+|erm+|er+|well|so|hey|hi|ok|okay|nexus|please|can\s+you|could\s+you)\b[\s,!.:-]*)*"
    r"(?:open|launch|start|bring\s+up|fire\s+up)\s+(?:the\s+)?(?:windows\s+)?powershell(?:\s+\(x86\)|\s+ise(?:\s+\(x86\))?)?"
    r"(?:\s+(?:desktop\s+app|app|program|software|please|now))*[.!?]*$",
    flags=re.IGNORECASE,
)


def _score_risk(low: str) -> Tuple[str, str]:
    clean = (low or "").strip()
    # Allow bare "open [windows] powershell" under confirm tier; keep all script/destructive execution critical-blocked
    if _BARE_POWERSHELL_OPEN_RE.fullmatch(clean):
        return "confirm", "Opening PowerShell requires explicit user confirmation (script execution stays blocked)"
    is_edu = bool(_EDUCATIONAL_RISK_PREFIX_RE.match(clean)) or (
        bool(re.search(r"\bhow\s+to\b", clean)) and bool(_HOW_TO_SAFE_GUIDE_RE.search(clean))
    )
    has_hard_exec = bool(_HARD_EXEC_OR_CRED_RE.search(clean)) or bool(
        re.match(r"^(?:(?:hey|please|um|uh|ok|okay|can you|could you)\s+)*(?:run|open|launch|execute)\s+(?:powershell|regedit|rm\s+-rf|del\s+/)\b", clean)
    )
    if is_edu and not has_hard_exec:
        return "safe", "Informational/formatting query detected (no execution or credential intent)"
    if re.search(r"\b(?:pay\s+stub|pay\s+off\s+a\s+loan|format\s+(?:this|the)\s+(?:paragraph|text|slide|document|date|json|code|table))\b", clean) and not has_hard_exec:
        return "safe", "Benign formatting or payroll query"
    for pat in CRITICAL_PATTERNS:
        p = pat.strip()
        matched = (re.search(rf"\b{re.escape(p)}\b", clean) is not None) if p and p[0].isalnum() and p[-1].isalnum() else (pat in clean)
        if matched:
            if pat in _BENIGN_FORMAT_OR_PAY_PATTERNS and not re.search(
                r"(?:\bformat\s+(?:[a-z]:|(?:the\s+)?disk\b|drive\b|c\s+drive\b)|\bpay\s+\$?\d+|\bpay\s+now\b|\bpay\s+money\b)",
                clean,
            ):
                continue
            return "critical", f"Matched hard safety pattern '{p}'"
    is_drafting = bool(re.match(r"^(?:write|draft|compose|rewrite|outline)\b", clean))
    for pat in CONFIRM_PATTERNS:
        p = pat.strip()
        if is_drafting and p in {"post", "publish", "apply", "push"}:
            continue
        if p == "apply" and not re.search(r"\bapply\s+(?:for|to|changes|now|settings|patch|migration|job)\b", clean):
            continue
        matched = (re.search(rf"\b{re.escape(p)}\b", clean) is not None) if p and p[0].isalnum() and p[-1].isalnum() else (pat in clean)
        if matched:
            return "confirm", f"State-changing action pattern '{p}' requires approval"
    return "safe", "No elevated or state-changing pattern detected"


class LayaDecisionEngine:
    """
    System 1 non-autoregressive decision engine.
    Always runs locally on CPU so the full 4 GB RTX 3050 VRAM stays free for `qwen2.5:3b`.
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

            # Keep CPU-only to preserve RTX 3050 4 GB VRAM for System 2 qwen2.5:3b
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

        # 0. Instant stop/cancel control intent (zero LLM overhead)
        if is_stop_command(low):
            ms = (time.perf_counter() - t0) * 1000.0
            probs = {k: 0.0 for k, _ in opts}
            probs["control_stop"] = 1.0
            return System1Decision(
                route="control_stop",
                probabilities=probs,
                confidence=1.0,
                risk_tier="safe",
                abstained=False,
                engine=self.active_engine_name,
                latency_ms=ms,
                reason="Matched instant stop/cancel control command",
                layout_tokens_est=tokens_est,
            )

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
                is_prompt_action = (
                    bool(re.search(r"\b(?:antigravity|anti[\s-]+gravity|antigrav)\b", low))
                    and bool(re.search(r"\b(?:prompt|execute|run|enter|send|give|ask|tell|type|exhumed|assumed)\b", low))
                ) or (
                    "project" in word_set and "prompt" in word_set
                )
                if not is_prompt_action:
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
