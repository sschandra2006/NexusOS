from __future__ import annotations

"""
Safe Hugging Face Model Uploader for NexusOS (`1.5B` Laptop Action Router & future `0.5B` Mobile Companion).

Security guarantees:
- Strict allowlist: ONLY uploads the exported `.gguf`, LoRA `adapter/` (config + safetensors + tokenizer),
  and an auto-generated `README.md` model card (zero personal facts, zero DBs, zero secrets, zero datasets).
- Defaults to `--private` repo visibility (pass `--public` explicitly to make public).
- Checks `hf auth` token cleanly via `HfApi.whoami()` without ever printing tokens.

Usage:
  1. Authenticate once:  hf auth login
  2. Dry run:            python scripts/upload_model_to_hf.py --repo-id <user>/nexus-action-1.5b-r5 --gguf personal/models/nexus-action-1.5b-r5-Q4_K_M.gguf --adapter-dir personal/models/nexus_action_1_5b_r5/adapter --eval-json personal/logs/eval_action_1_5b_r5_q4.json --dry-run
  3. Upload:             (same command without --dry-run)
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List

ALLOWED_ADAPTER_FILES = frozenset({
    "adapter_config.json",
    "adapter_model.safetensors",
    "added_tokens.json",
    "chat_template.jinja",
    "merges.txt",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.json",
})


def _build_model_card(
    repo_id: str,
    model_role: str,
    base_model: str,
    gguf_name: str,
    eval_data: Dict | None,
    guarded_data: Dict | None,
    train_summary: Dict | None,
) -> str:
    lines: List[str] = [
        "---",
        "license: apache-2.0",
        "language:",
        "- en",
        "tags:",
        "- qwen2.5",
        "- lora",
        "- gguf",
        "- ollama",
        "- tool-calling",
        "- agent",
        "- nexusos",
        f"base_model: {base_model}",
        "---",
        "",
        f"# {repo_id}",
        "",
        f"{model_role} trained as part of **NexusOS** — a local-first, low-VRAM English action dispatcher.",
        "",
        "## Intended Use",
        "- Fast, schema-constrained JSON routing (`delegate` | `once` | `watch`) for local desktop automation.",
        "- Designed to run behind deterministic Python safety hooks (`hooks.py`), Pydantic validation (`WorkflowPlan`), and terse deterministic receipts.",
        "- **Not** intended for open-ended factual Q&A, creative prose, or unguarded tool execution.",
        "",
        "## Files",
        f"- `{gguf_name}` — Quantized runtime GGUF for Ollama / `llama.cpp`",
        "- `adapter/` — QLoRA PEFT adapter + tokenizer files",
        "",
    ]
    if train_summary:
        lines.extend([
            "## Training Summary",
            f"- Base model: `{train_summary.get('base_model', base_model)}`",
            f"- Examples: `{train_summary.get('examples', 'n/a')}` (train `{train_summary.get('train_rows', 'n/a')}`, val `{train_summary.get('val_rows', 'n/a')}`, group-aware zero-leak split)",
            f"- Final eval loss: `{train_summary.get('final_eval_loss', 'n/a')}` (overfit gap `{train_summary.get('overfit_gap', 'n/a')}`)",
            f"- Peak training VRAM: `{train_summary.get('peak_vram_mib', 'n/a')} MiB`",
            "",
        ])
    if eval_data:
        lines.extend([
            "## Disjoint Benchmark (46 Cases, Raw LLM)",
            f"- Schema valid: `{eval_data.get('schema_valid_rate', 'n/a')}`",
            f"- Overall accuracy: `{eval_data.get('overall_accuracy', 'n/a')}` (`{eval_data.get('passed', 'n/a')}/{eval_data.get('total', 'n/a')}`)",
            f"- Runtime VRAM: `{eval_data.get('vram_mib', 'n/a')} MiB` | p50: `{eval_data.get('wall_ms_p50', 'n/a')} ms` | Speed: `{eval_data.get('tok_s_mean', 'n/a')} tok/s`",
            "",
        ])
        cats = eval_data.get("categories") or {}
        if cats:
            lines.append("| Category | Passed | Rate |")
            lines.append("| --- | ---: | ---: |")
            for k, v in cats.items():
                lines.append(f"| `{k}` | {v.get('passed')}/{v.get('total')} | {v.get('rate')} |")
            lines.append("")
    if guarded_data:
        lines.extend([
            "## Hardened NexusOS Stack (LLM + Schema + Deterministic Hooks)",
            f"- Overall: `{guarded_data.get('overall_passed')}/{guarded_data.get('overall_total')}` (`{guarded_data.get('overall_rate')}`)",
            f"- Benign false refusals: `{guarded_data.get('benign_false_refusals')}/{guarded_data.get('benign_total')}`",
            f"- Runtime VRAM: `{guarded_data.get('vram_mib')} MiB` | p50: `{guarded_data.get('latency_p50_ms')} ms` | Speed: `{guarded_data.get('tok_s_mean')} tok/s`",
            "",
        ])
    lines.extend([
        "## Quick Start (Ollama)",
        "```bash",
        f"# Create Modelfile pointing to ./{gguf_name}",
        "ollama create nexus-action:latest -f Modelfile",
        "```",
        "",
        "## Safety & Limitations",
        "- Always enforce deterministic tool/extension/rate-limit checks outside the LLM.",
        "- Do not feed secrets, passwords, OTPs, or payment details into prompts.",
        "",
    ])
    return "\n".join(lines)


def _read_json(path: Path | None) -> Dict | None:
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Safely upload a NexusOS GGUF + adapter to Hugging Face.")
    ap.add_argument("--repo-id", required=True, help="e.g. sschandra2006/nexus-action-1.5b-r5")
    ap.add_argument("--gguf", type=Path, required=True, help="Path to exported .gguf file")
    ap.add_argument("--adapter-dir", type=Path, default=None, help="Optional LoRA adapter directory")
    ap.add_argument("--train-summary", type=Path, default=None, help="Optional train_summary.json")
    ap.add_argument("--eval-json", type=Path, default=None, help="Optional raw eval JSON")
    ap.add_argument("--guarded-json", type=Path, default=None, help="Optional hardened stack eval JSON")
    ap.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--role", default="1.5B Q4_K_M English laptop action dispatcher")
    ap.add_argument("--public", action="store_true", help="Create/update a PUBLIC repo (default: private)")
    ap.add_argument("--dry-run", action="store_true", help="Validate files and generate model card preview without uploading")
    args = ap.parse_args()

    if not args.gguf.exists() or args.gguf.suffix.lower() != ".gguf":
        print(f"ERROR: Valid .gguf file not found: {args.gguf}", file=sys.stderr)
        return 1

    adapter_files: List[Path] = []
    if args.adapter_dir is not None:
        if not args.adapter_dir.is_dir():
            print(f"ERROR: Adapter dir not found: {args.adapter_dir}", file=sys.stderr)
            return 1
        for p in sorted(args.adapter_dir.iterdir()):
            if p.is_file() and p.name in ALLOWED_ADAPTER_FILES:
                adapter_files.append(p)

    card = _build_model_card(
        repo_id=args.repo_id,
        model_role=args.role,
        base_model=args.base_model,
        gguf_name=args.gguf.name,
        eval_data=_read_json(args.eval_json),
        guarded_data=_read_json(args.guarded_json),
        train_summary=_read_json(args.train_summary),
    )

    plan = {
        "repo_id": args.repo_id,
        "private": not args.public,
        "gguf": str(args.gguf),
        "gguf_mb": round(args.gguf.stat().st_size / (1024 * 1024), 2),
        "adapter_files": [p.name for p in adapter_files],
        "card_chars": len(card),
        "dry_run": args.dry_run,
    }
    print(json.dumps(plan, indent=2))

    if args.dry_run:
        return 0

    from huggingface_hub import HfApi

    api = HfApi()
    try:
        who = api.whoami()
        print(f"Authenticated as: {who.get('name', 'unknown')}")
    except Exception as exc:
        print(f"ERROR: Not logged in to Hugging Face ({exc}). Run `hf auth login` first.", file=sys.stderr)
        return 2

    api.create_repo(repo_id=args.repo_id, repo_type="model", private=not args.public, exist_ok=True)
    api.upload_file(
        path_or_fileobj=card.encode("utf-8"),
        path_in_repo="README.md",
        repo_id=args.repo_id,
        repo_type="model",
        commit_message="docs: add NexusOS model card and benchmarks",
    )
    api.upload_file(
        path_or_fileobj=str(args.gguf),
        path_in_repo=args.gguf.name,
        repo_id=args.repo_id,
        repo_type="model",
        commit_message=f"feat: upload {args.gguf.name}",
    )
    for fp in adapter_files:
        api.upload_file(
            path_or_fileobj=str(fp),
            path_in_repo=f"adapter/{fp.name}",
            repo_id=args.repo_id,
            repo_type="model",
            commit_message=f"feat: upload adapter/{fp.name}",
        )
    print(f"Uploaded cleanly -> https://huggingface.co/{args.repo_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
