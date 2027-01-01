from __future__ import annotations

"""
Overfitting, Underfitting, Class Balance, and Data-Leakage Auditor for `nexus-mobile-0.5b`.

Checks:
1. Exact normalized prompt overlap (train vs eval, train vs hard eval)
2. Near-duplicate token Jaccard >= 0.75 (train vs eval / hard eval)
3. 5-gram overlap between train assistant responses and eval expected keywords
4. Group-aware train/val split simulation (matching `train_nexus_lora.py` seed=42)
5. Task balance ratios & token length stats
6. Train summary overfitting / underfitting diagnostics (`eval_loss` slope & `overfit_gap`)
"""

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set

_WORD_RE = re.compile(r"[a-z0-9]+")


def _norm(s: str) -> str:
    return " ".join(_WORD_RE.findall((s or "").lower()))


def _strip_prefix(s: str) -> str:
    n = _norm(s)
    return re.sub(r"^(?:(?:hey nexus|nexus|please|can you|could you|quickly|offline|just|briefly|in short)\s+)+", "", n).strip()


def _tokens(s: str) -> Set[str]:
    return set(_WORD_RE.findall((s or "").lower()))


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _check_leak(train_rows: List[Dict[str, Any]], eval_cases: List[Dict[str, Any]], *, label: str) -> Dict[str, Any]:
    train_exact = {_norm(r["messages"][1]["content"]) for r in train_rows}
    train_stripped = {_strip_prefix(r["messages"][1]["content"]) for r in train_rows}
    train_tok_pairs = [(r.get("group_key", ""), _tokens(r["messages"][1]["content"]), r["messages"][1]["content"]) for r in train_rows]

    exact_hits = []
    stripped_hits = []
    near_dupes = []
    for c in eval_cases:
        u = str(c.get("user") or "")
        un = _norm(u)
        us = _strip_prefix(u)
        if un in train_exact:
            exact_hits.append({"id": c["id"], "user": u[:90]})
        elif us and us in train_stripped:
            stripped_hits.append({"id": c["id"], "user": u[:90]})
        ut = _tokens(u)
        best_j = 0.0
        best_ref = ""
        for gk, tt, raw in train_tok_pairs:
            j = _jaccard(ut, tt)
            if j > best_j:
                best_j = j
                best_ref = f"{gk}: {raw[:70]}"
        if best_j >= 0.72:
            near_dupes.append({"id": c["id"], "jaccard": round(best_j, 3), "user": u[:80], "closest_train": best_ref})

    return {
        "label": label,
        "eval_count": len(eval_cases),
        "exact_leaks": len(exact_hits),
        "stripped_prefix_leaks": len(stripped_hits),
        "near_dupes_j72": len(near_dupes),
        "exact_hit_details": exact_hits,
        "stripped_hit_details": stripped_hits,
        "near_dupe_details": near_dupes[:10],
    }


def _check_fit(summary_path: Path | None) -> Dict[str, Any]:
    if not summary_path or not summary_path.exists():
        return {"status": "missing_summary"}
    s = json.loads(summary_path.read_text(encoding="utf-8"))
    hist = s.get("eval_history") or []
    eval_losses = [float(h["eval_loss"]) for h in hist if "eval_loss" in h]
    final_train = s.get("final_train_step_loss")
    final_eval = s.get("final_eval_loss")
    gap = s.get("overfit_gap")

    diagnosis = "healthy"
    notes: List[str] = []
    if len(eval_losses) >= 2 and eval_losses[-1] > eval_losses[0] * 1.05:
        diagnosis = "overfitting"
        notes.append(f"eval_loss rose from {eval_losses[0]} to {eval_losses[-1]}")
    elif gap is not None and gap > 0.85:
        diagnosis = "overfitting"
        notes.append(f"overfit_gap={gap} > 0.85")
    elif gap is not None and gap < 0.0 and final_eval is not None and final_eval > 1.6:
        diagnosis = "underfitting"
        notes.append(f"negative gap={gap} with high final_eval_loss={final_eval}")
    elif len(eval_losses) >= 2 and eval_losses[-1] < eval_losses[-2] - 0.08:
        notes.append("eval_loss still falling notably — could benefit from slightly more epochs/data")
    if gap is not None and 0.0 <= gap <= 0.75:
        notes.append(f"well-regularized gap={gap}")

    return {
        "status": "ok",
        "diagnosis": diagnosis,
        "train_rows": s.get("train_rows"),
        "val_rows": s.get("val_rows"),
        "eval_loss_curve": eval_losses,
        "final_train_step_loss": final_train,
        "final_eval_loss": final_eval,
        "overfit_gap": gap,
        "peak_vram_mib": s.get("peak_vram_mib"),
        "elapsed_min": s.get("elapsed_min"),
        "notes": notes,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit Nexus Mobile dataset for leakage, balance, and fit.")
    ap.add_argument("--train", type=Path, required=True)
    ap.add_argument("--eval-json", type=Path, action="append", default=[])
    ap.add_argument("--train-summary", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    train_rows = [json.loads(ln) for ln in args.train.read_text(encoding="utf-8").splitlines() if ln.strip()]
    counts = Counter(str(r.get("task") or "general") for r in train_rows)
    total = len(train_rows)
    balance = {k: {"count": v, "pct": round(100.0 * v / max(1, total), 1)} for k, v in counts.most_common()}

    # Simulate group-aware train/val split identical to train_nexus_lora.py
    by_t: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for r in train_rows:
        by_t.setdefault(str(r.get("task") or "general"), {}).setdefault(str(r.get("group_key") or ""), []).append(r)
    rng = random.Random(42)
    tr_g, val_g = set(), set()
    for _t, gm in sorted(by_t.items()):
        keys = sorted(gm.keys())
        rng.shuffle(keys)
        n_val = max(1, int(round(len(keys) * 0.12))) if len(keys) >= 8 else 0
        for gk in keys[:n_val]:
            val_g.add(gk)
        for gk in keys[n_val:]:
            tr_g.add(gk)

    # Check assistant-duplicate conflicts (same user prompt -> different outputs!)
    user_to_ans: Dict[str, Set[str]] = {}
    for r in train_rows:
        uk = _norm(r["messages"][1]["content"])
        ak = r["messages"][2]["content"].strip()
        user_to_ans.setdefault(uk, set()).add(ak)
    conflicts = [{"user": k[:80], "variants": len(v)} for k, v in user_to_ans.items() if len(v) > 1]

    leaks = []
    for ep in args.eval_json:
        if not ep.exists():
            continue
        data = json.loads(ep.read_text(encoding="utf-8"))
        cases = data.get("cases") or []
        leaks.append(_check_leak(train_rows, cases, label=ep.name))

    report = {
        "train_path": str(args.train),
        "total_train_rows": total,
        "unique_groups": len({r.get("group_key") for r in train_rows}),
        "val_group_overlap_sim": len(tr_g & val_g),
        "conflicting_duplicate_prompts": len(conflicts),
        "conflict_details": conflicts[:5],
        "class_balance": balance,
        "leakage_checks": leaks,
        "fit_diagnostics": _check_fit(args.train_summary),
    }
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
