from __future__ import annotations

"""
Attention-focused context routing & parallel option layout for NEXUS.

Designed around 4 GB VRAM budgets (RTX 3050 Laptop GPU + qwen2.5:3b @ num_ctx=2048–4096):
- Ranks context spans using scaled dot-product attention over TF-weighted n-gram vectors
  with optional recency decay so stale steps never drown out the active command.
- Packs compact parallel option layouts ([CTX] / [Q] / [OPT_i]) mirroring Laya's
  non-autoregressive decision layout so every option competes fairly in one pass.
- Prunes System 2 prompts cleanly under a hard token budget and records tokens saved.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Tuple

_STOPWORDS = frozenset(
    {
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "to", "of",
        "in", "on", "at", "for", "with", "and", "or", "but", "if", "then", "that",
        "this", "it", "my", "me", "i", "you", "your", "can", "could", "would",
        "please", "just", "very", "into", "from", "by", "as", "do", "does", "did",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9_:/.-]+")


def estimate_tokens(text: str) -> int:
    """Fast conservative token estimate (~4 chars/token)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _extract_features(text: str) -> Counter:
    """Unigrams + bigrams with stopword damping for crisp lexical attention."""
    raw = [t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) > 1]
    filtered = [t for t in raw if t not in _STOPWORDS]
    feats = Counter(filtered)
    # Include bigrams for short phrases like "open youtube", "delete account", "press enter"
    for i in range(len(raw) - 1):
        bg = f"{raw[i]}_{raw[i + 1]}"
        feats[bg] += 1.25
    return feats


def _cosine_scaled_dot(q_vec: Counter, k_vec: Counter, temperature: float = 0.35) -> float:
    if not q_vec or not k_vec:
        return 0.0
    shared = set(q_vec) & set(k_vec)
    if not shared:
        return 0.0
    dot = sum(q_vec[t] * k_vec[t] for t in shared)
    q_norm = math.sqrt(sum(v * v for v in q_vec.values()))
    k_norm = math.sqrt(sum(v * v for v in k_vec.values()))
    if q_norm == 0.0 or k_norm == 0.0:
        return 0.0
    dim = max(1.0, float(len(q_vec) + len(k_vec)) * 0.5)
    # Normalized cosine boosted by sqrt(dim) scaling, clamped cleanly for softmax stability
    sim = dot / (q_norm * k_norm)
    return (sim * math.sqrt(min(dim, 16.0))) / max(temperature, 0.05)


def softmax(logits: Sequence[float]) -> List[float]:
    if not logits:
        return []
    m = max(logits)
    exps = [math.exp(max(-40.0, min(40.0, x - m))) for x in logits]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def similarity_scores(
    query: str,
    candidates: Sequence[str],
) -> List[float]:
    """Compute raw [0.0, 1.0] lexical cosine similarities (safe for threshold gating regardless of pool size)."""
    if not candidates:
        return []
    q_vec = _extract_features(query)
    if not q_vec:
        return [0.0] * len(candidates)
    q_norm = math.sqrt(sum(v * v for v in q_vec.values()))
    if q_norm == 0.0:
        return [0.0] * len(candidates)
    out: List[float] = []
    for text in candidates:
        k_vec = _extract_features(text)
        if not k_vec:
            out.append(0.0)
            continue
        shared = set(q_vec) & set(k_vec)
        if not shared:
            out.append(0.0)
            continue
        dot = sum(q_vec[t] * k_vec[t] for t in shared)
        k_norm = math.sqrt(sum(v * v for v in k_vec.values()))
        out.append(round(dot / (q_norm * k_norm), 4) if k_norm else 0.0)
    return out


def attention_scores(
    query: str,
    candidates: Sequence[str],
    recency_weights: Sequence[float] | None = None,
    temperature: float = 0.45,
) -> List[float]:
    """Compute normalized attention weights over candidate spans for a query."""
    if not candidates:
        return []
    q_vec = _extract_features(query)
    logits: List[float] = []
    for idx, text in enumerate(candidates):
        k_vec = _extract_features(text)
        score = _cosine_scaled_dot(q_vec, k_vec, temperature=temperature)
        if recency_weights and idx < len(recency_weights):
            score += float(recency_weights[idx])
        logits.append(score)
    return softmax(logits)


@dataclass
class AttentionBudgetResult:
    selected_spans: List[Dict[str, object]] = field(default_factory=list)
    dropped_count: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    tokens_saved: int = 0
    max_tokens: int = 1200

    def to_context_text(self) -> str:
        return "\n".join(str(s["text"]) for s in self.selected_spans if s.get("text"))

    def summary(self) -> Dict[str, object]:
        return {
            "selected": len(self.selected_spans),
            "dropped": self.dropped_count,
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "tokens_saved": self.tokens_saved,
            "budget": self.max_tokens,
        }


def prune_context_for_system2(
    query: str,
    spans: Sequence[Dict[str, object]],
    max_tokens: int = 1200,
    min_attention: float = 0.0,
) -> AttentionBudgetResult:
    """
    Select highest-attention context spans that fit within `max_tokens`.
    Each span dict supports: {"label": str, "text": str, "priority": float (optional), "recency": float (optional)}.
    Always preserves original chronological order in the final output.
    """
    if not spans:
        return AttentionBudgetResult(max_tokens=max_tokens)

    texts = [str(s.get("text") or "") for s in spans]
    recency = [float(s.get("recency") or 0.0) + float(s.get("priority") or 0.0) for s in spans]
    weights = attention_scores(query, texts, recency_weights=recency)
    tokens_before = sum(estimate_tokens(t) for t in texts)

    ranked: List[Tuple[int, float, int, Dict[str, object]]] = []
    for idx, (span, w) in enumerate(zip(spans, weights)):
        tok = estimate_tokens(texts[idx])
        if w < min_attention:
            continue
        # Score density favors compact, high-signal spans inside a tight 4 GB VRAM context
        ranked.append((idx, w, tok, span))

    ranked.sort(key=lambda item: item[1], reverse=True)

    chosen_indices: set[int] = set()
    used = 0
    for idx, w, tok, span in ranked:
        if used + tok <= max_tokens:
            chosen_indices.add(idx)
            used += tok

    selected: List[Dict[str, object]] = []
    for idx, span in enumerate(spans):
        if idx in chosen_indices:
            selected.append(
                {
                    "label": str(span.get("label") or f"span_{idx}"),
                    "text": texts[idx],
                    "attention": round(weights[idx], 4),
                    "tokens": estimate_tokens(texts[idx]),
                }
            )

    dropped = len(spans) - len(selected)
    return AttentionBudgetResult(
        selected_spans=selected,
        dropped_count=dropped,
        tokens_before=tokens_before,
        tokens_after=used,
        tokens_saved=max(0, tokens_before - used),
        max_tokens=max_tokens,
    )


def build_parallel_option_layout(
    command: str,
    options: Sequence[Tuple[str, str]],
    context_text: str = "",
    max_context_chars: int = 1200,
) -> Dict[str, object]:
    """
    Construct a compact parallel-option decision layout modeled on Laya's single-pass
    architecture: `[CTX] ... [Q] ... [OPT_0] ... [OPT_1] ...`
    """
    ctx = (context_text or "").strip()[:max_context_chars]
    packed_options = [{"id": key, "desc": desc} for key, desc in options]
    prompt_parts = []
    if ctx:
        prompt_parts.append(f"[CTX] {ctx}")
    prompt_parts.append(f"[Q] {command.strip()}")
    for i, (key, desc) in enumerate(options):
        prompt_parts.append(f"[OPT_{i}:{key}] {desc}")
    packed_text = "\n".join(prompt_parts)
    return {
        "layout": "parallel_option_attention",
        "context_chars": len(ctx),
        "options": packed_options,
        "packed_tokens_est": estimate_tokens(packed_text),
        "packed_text": packed_text,
    }
