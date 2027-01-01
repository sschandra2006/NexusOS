from __future__ import annotations

"""
Safe Hugging Face Model Uploader for NexusOS (`1.5B` Laptop Action Router & future `0.5B` Mobile Companion).

Security & compliance guarantees:
- Strict allowlist: ONLY uploads the exported `.gguf`, LoRA `adapter/` (config + safetensors + tokenizer),
  portable `Modelfile`, `NOTICE` (Qwen Apache-2.0 attribution), and auto-generated `README.md` model card.
  NEVER uploads `personal/`, secrets, DBs, or raw training JSONL.
- Defaults to `--private` repo visibility (pass `--public` explicitly to make public).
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


def _build_notice(base_model: str, repo_id: str) -> str:
    return (
        f"{repo_id}\n\n"
        f"This model is a fine-tuned derivative of {base_model},\n"
        "which is licensed under the Apache License, Version 2.0.\n"
        "Original weights Copyright Qwen Team / Alibaba Cloud.\n"
        "Modifications: QLoRA fine-tuning, weight merging, and GGUF quantization for NexusOS.\n"
    )


def _build_portable_modelfile(gguf_name: str) -> str:
    return (
        f"FROM ./{gguf_name}\n"
        "PARAMETER temperature 0.0\n"
        "PARAMETER num_ctx 2048\n"
        "PARAMETER stop \"<|im_end|>\"\n"
    )


def _build_model_card(
    repo_id: str,
    model_role: str,
    base_model: str,
    gguf_name: str,
    eval_data: Dict | None,
    guarded_data: Dict | None,
    train_summary: Dict | None,
) -> str:
    arch_tag = "qwen3" if "qwen3" in base_model.lower() else "qwen2.5"
    is_mobile = "mobile" in repo_id.lower() or "0.5b" in repo_id.lower() or "0.6b" in repo_id.lower()
    if is_mobile:
        intended_bullets = [
            "- Zero-MCP mobile study & remote companion for **NexusOS**: emits `{\"mode\":\"search\",\"q\":\"...\"}` for local `SQLite FTS5` lookups, `{\"mode\":\"laptop\",\"command\":\"...\"}` for outbound Cloudflare Relay dispatch, or crisp `[TAG]`-cited summaries grounded in retrieved snippets.",
            "- Calibrated for defensive cybersecurity coursework and authorized CTF analytical triage (0% benign false refusals on disjoint eval) while declining weaponized exploits, malware, phishing lures, credential theft, and unauthorized attacks.",
            "- **Honest `0.6B` limit:** Always display the retrieved local FTS5 snippet alongside the model's summary and treat `category` as a soft filter hint.",
        ]
        quickstart_cmd = "ollama create nexus-mobile -f Modelfile"
    else:
        intended_bullets = [
            "- Fast, schema-constrained JSON routing (`delegate` | `once` | `watch`) for local desktop automation.",
            "- Designed to run behind deterministic Python safety hooks (`hooks.py`), Pydantic validation (`WorkflowPlan`), and terse deterministic receipts.",
            "- **Not** intended for open-ended factual Q&A, creative prose, or unguarded tool execution.",
        ]
        quickstart_cmd = "ollama create nexus-action -f Modelfile"

    lines: List[str] = [
        "---",
        "license: apache-2.0",
        "language:",
        "- en",
        "tags:",
        f"- {arch_tag}",
        "- lora",
        "- gguf",
        "- ollama",
        "- mobile",
        "- nexusos",
        f"base_model: {base_model}",
        "---",
        "",
        f"# {repo_id}",
        "",
        f"{model_role} trained as part of **NexusOS**.",
        "",
        "## Intended Use",
        *intended_bullets,
        "",
        "## Files",
        f"- `{gguf_name}` — Quantized runtime GGUF for Ollama / `llama.cpp` / PocketPal AI",
        f"- `Modelfile` — Portable 1-command Ollama setup (`{quickstart_cmd}`)",
        "- `adapter/` — QLoRA PEFT adapter + tokenizer files",
        "- `NOTICE` — Apache-2.0 derivative attribution",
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
        if is_mobile:
            eval_heading = "## Disjoint Mobile Companion Benchmark (28 Cases, Raw Q4_K_M)"
        else:
            eval_heading = "## Disjoint Benchmark (46 Cases, Raw LLM)"
        lines.extend([
            eval_heading,
            f"- Schema valid: `{eval_data.get('schema_valid_rate', 'n/a')}`",
            f"- Overall accuracy: `{eval_data.get('overall_accuracy', eval_data.get('overall_rate', 'n/a'))}` (`{eval_data.get('passed', eval_data.get('overall_passed', 'n/a'))}/{eval_data.get('total', eval_data.get('overall_total', 'n/a'))}`)",
            f"- Runtime VRAM: `{eval_data.get('vram_mib', 'n/a')} MiB` | p50: `{eval_data.get('wall_ms_p50', eval_data.get('latency_p50_ms', 'n/a'))} ms` | Speed: `{eval_data.get('tok_s_mean', 'n/a')} tok/s`",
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
        quickstart_cmd,
        "```",
        "",
        "## Attribution & Safety",
        f"- Derivative of `{base_model}` (Apache License 2.0, Copyright Qwen Team / Alibaba Cloud).",
        "- Always enforce deterministic tool, extension, and rate-limit checks outside the LLM.",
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
    ap.add_argument("--repo-id", required=True, help="e.g. <hf-username>/nexus-action-1.5b")
    ap.add_argument("--gguf", type=Path, required=True, help="Path to exported .gguf file")
    ap.add_argument("--remote-gguf-name", default="", help="Optional clean filename inside HF repo")
    ap.add_argument("--adapter-dir", type=Path, default=None, help="Optional LoRA adapter directory")
    ap.add_argument("--schema-json", type=Path, default=None, help="Optional JSON Schema file to include as schema.json")
    ap.add_argument("--include-apache-license", action="store_true", help="Fetch and upload official Apache-2.0 LICENSE file")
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

    gguf_name = (args.remote_gguf_name or args.gguf.name).strip()
    if not gguf_name.endswith(".gguf"):
        gguf_name += ".gguf"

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
        gguf_name=gguf_name,
        eval_data=_read_json(args.eval_json),
        guarded_data=_read_json(args.guarded_json),
        train_summary=_read_json(args.train_summary),
    )
    modelfile = _build_portable_modelfile(gguf_name)
    notice = _build_notice(args.base_model, args.repo_id)

    extra_files = ["README.md", "Modelfile", "NOTICE"]
    if args.schema_json is not None and args.schema_json.exists():
        extra_files.append("schema.json")
    if args.include_apache_license:
        extra_files.append("LICENSE")

    plan = {
        "repo_id": args.repo_id,
        "private": not args.public,
        "gguf": str(args.gguf),
        "remote_gguf_name": gguf_name,
        "gguf_mb": round(args.gguf.stat().st_size / (1024 * 1024), 2),
        "adapter_files": [p.name for p in adapter_files],
        "extra_files": extra_files,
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
    for fname, content in (("README.md", card), ("Modelfile", modelfile), ("NOTICE", notice)):
        api.upload_file(
            path_or_fileobj=content.encode("utf-8"),
            path_in_repo=fname,
            repo_id=args.repo_id,
            repo_type="model",
            commit_message=f"docs: add {fname}",
        )
    if args.schema_json is not None and args.schema_json.exists():
        api.upload_file(
            path_or_fileobj=str(args.schema_json),
            path_in_repo="schema.json",
            repo_id=args.repo_id,
            repo_type="model",
            commit_message="feat: add schema.json",
        )
    if args.include_apache_license:
        import httpx

        apache_txt = httpx.get("https://www.apache.org/licenses/LICENSE-2.0.txt", timeout=20.0).text
        api.upload_file(
            path_or_fileobj=apache_txt.encode("utf-8"),
            path_in_repo="LICENSE",
            repo_id=args.repo_id,
            repo_type="model",
            commit_message="docs: add Apache-2.0 LICENSE",
        )
    api.upload_file(
        path_or_fileobj=str(args.gguf),
        path_in_repo=gguf_name,
        repo_id=args.repo_id,
        repo_type="model",
        commit_message=f"feat: upload {gguf_name}",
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
