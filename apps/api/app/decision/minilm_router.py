from __future__ import annotations

"""
CPU-only English-only Stage-1 Intent Router using cached `all-MiniLM-L6-v2` (`int8` ONNX).

- Runs strictly on `CPUExecutionProvider` via `onnxruntime` (already in requirements.txt)
  so **0 MB** of RTX 3050 VRAM is consumed.
- Lazy-loaded and safely returns `None` when the exported ONNX file is not present
  or when confidence/margin falls below thresholds (honest abstention -> Stage-2 LLM).
"""

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

DEFAULT_EXEMPLARS: List[Tuple[str, str]] = [
    ("local_action", "open chrome browser"),
    ("local_action", "launch notepad"),
    ("local_action", "open youtube"),
    ("local_action", "check my github repositories"),
    ("local_action", "bring up my email inbox"),
    ("local_action", "open linkedin"),
    ("local_action", "search google for python tutorials"),
    ("local_action", "play lo-fi music on youtube"),
    ("local_action", "open calculator app"),
    ("local_action", "make the volume louder"),
    ("local_action", "mute system audio"),
    ("local_action", "take a screenshot"),
    ("local_action", "what time is it right now"),
    ("local_action", "open vs code"),
    ("desktop_control", "click the save button"),
    ("desktop_control", "press enter on the active dialog"),
    ("desktop_control", "minimize this window"),
    ("desktop_control", "maximize chrome window"),
    ("desktop_control", "close this tab"),
    ("desktop_control", "scroll down the webpage"),
    ("desktop_control", "copy the selected text"),
    ("desktop_control", "type hello world into notepad"),
    ("desktop_control", "focus the address bar"),
    ("desktop_control", "inspect the controls in this window"),
    ("chat_draft", "explain how attention works in transformers"),
    ("chat_draft", "summarize this article for me"),
    ("chat_draft", "draft a polite thank you email"),
    ("chat_draft", "rewrite this paragraph concisely"),
    ("chat_draft", "write a short linkedin post"),
    ("chat_draft", "compare two python libraries"),
    ("chat_draft", "help me prepare for an interview"),
    ("chat_draft", "create a tailored resume bullet"),
    ("ask_user", "do that thing for me"),
    ("ask_user", "handle everything"),
    ("ask_user", "open something"),
    ("ask_user", "fix it somehow"),
]


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    v = vec.astype(np.float32, copy=False)
    norm = float(np.linalg.norm(v))
    return v / norm if norm > 1e-8 else v


def score_route_margins(
    query_vec: np.ndarray,
    exemplar_routes: Sequence[str],
    exemplar_matrix: np.ndarray,
) -> Tuple[str, float, float, Dict[str, float]]:
    """Compute max cosine similarity per route and top1 - top2 margin."""
    q = _l2_normalize(query_vec)
    sims = exemplar_matrix @ q
    per_route: Dict[str, float] = {}
    for route, score in zip(exemplar_routes, sims.tolist()):
        prev = per_route.get(route, -1.0)
        if score > prev:
            per_route[route] = float(score)
    ranked = sorted(per_route.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked:
        return "ask_user", 0.0, 0.0, {}
    top1_route, top1_score = ranked[0]
    top2_score = ranked[1][1] if len(ranked) > 1 else 0.0
    return top1_route, top1_score, top1_score - top2_score, per_route


class MiniLMIntentRouter:
    """Optional CPU-only `all-MiniLM-L6-v2` `int8` ONNX Stage-1 intent router."""

    def __init__(
        self,
        onnx_path: Optional[Path] = None,
        min_score: float = 0.55,
        min_margin: float = 0.08,
        embed_fn: Optional[Callable[[str], np.ndarray]] = None,
        exemplars: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> None:
        raw = str(onnx_path) if onnx_path else (os.environ.get("NEXUS_MINILM_ONNX_PATH") or "").strip()
        default_path = Path(__file__).resolve().parents[4] / "personal" / "models" / "minilm_l6_int8.onnx"
        self.onnx_path = Path(raw) if raw else default_path
        self.min_score = float(min_score)
        self.min_margin = float(min_margin)
        self._embed_fn = embed_fn
        self._exemplars = list(exemplars or DEFAULT_EXEMPLARS)
        self._lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None
        self._ex_routes: List[str] = []
        self._ex_matrix: Optional[np.ndarray] = None

    @property
    def available(self) -> bool:
        if self._embed_fn is not None:
            return True
        return self.onnx_path.is_file() and (self.onnx_path.with_name("minilm_tokenizer.json").is_file())

    def _ensure_loaded(self) -> bool:
        if self._ex_matrix is not None:
            return True
        with self._lock:
            if self._ex_matrix is not None:
                return True
            if self._embed_fn is not None:
                vecs = [_l2_normalize(self._embed_fn(txt)) for _, txt in self._exemplars]
                self._ex_routes = [r for r, _ in self._exemplars]
                self._ex_matrix = np.stack(vecs, axis=0)
                return True
            if not self.available:
                return False
            try:
                import onnxruntime as ort  # type: ignore
                from tokenizers import Tokenizer  # type: ignore

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                opts.inter_op_num_threads = 1
                self._session = ort.InferenceSession(
                    str(self.onnx_path),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                self._tokenizer = Tokenizer.from_file(str(self.onnx_path.with_name("minilm_tokenizer.json")))
                self._tokenizer.enable_truncation(max_length=64)
                vecs = [_l2_normalize(self._run_onnx(txt)) for _, txt in self._exemplars]
                self._ex_routes = [r for r, _ in self._exemplars]
                self._ex_matrix = np.stack(vecs, axis=0)
                return True
            except Exception:
                return False

    def _run_onnx(self, text: str) -> np.ndarray:
        enc = self._tokenizer.encode(text)
        ids = np.array([enc.ids], dtype=np.int64)
        mask = np.array([enc.attention_mask], dtype=np.int64)
        type_ids = np.zeros_like(ids, dtype=np.int64)
        inputs = {"input_ids": ids, "attention_mask": mask}
        names = {i.name for i in self._session.get_inputs()}
        if "token_type_ids" in names:
            inputs["token_type_ids"] = type_ids
        out = self._session.run(None, inputs)[0]  # [1, seq, 384]
        mask_f = mask[..., None].astype(np.float32)
        pooled = (out * mask_f).sum(axis=1) / np.maximum(mask_f.sum(axis=1), 1e-6)
        return pooled[0].astype(np.float32)

    def classify(self, command: str) -> Optional[Dict[str, Any]]:
        clean = (command or "").strip()
        if not clean or not self._ensure_loaded():
            return None
        assert self._ex_matrix is not None
        t0 = time.perf_counter()
        q_vec = self._embed_fn(clean) if self._embed_fn is not None else self._run_onnx(clean)
        route, top1, margin, scores = score_route_margins(q_vec, self._ex_routes, self._ex_matrix)
        lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if top1 < self.min_score or margin < self.min_margin:
            return None
        return {
            "route": route,
            "score": round(top1, 4),
            "margin": round(margin, 4),
            "scores": {k: round(v, 4) for k, v in scores.items()},
            "latency_ms": lat_ms,
            "engine": "minilm_onnx_int8",
            "vram_mb": 0,
        }

    def status(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "loaded": self._ex_matrix is not None,
            "onnx_path": str(self.onnx_path),
            "vram_mb": 0,
            "min_score": self.min_score,
            "min_margin": self.min_margin,
        }
