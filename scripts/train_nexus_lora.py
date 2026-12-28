from __future__ import annotations

"""
Phase 5 QLoRA fine-tuning & GGUF export driver for NexusOS.

Target base models (non-thinking Instruct variants):
- `Qwen/Qwen2.5-1.5B-Instruct` (~1.0 GiB Q4_K_M, ~115–145 tok/s on RTX 3050 4 GB)
- `Qwen/Qwen2.5-3B-Instruct`   (~1.8 GiB Q4_K_M, ~65–75 tok/s on RTX 3050 4 GB)
- `Qwen/Qwen3-1.7B`            (with non-thinking Instruct format)

Supports `--dry-run` on machines without `torch`/`unsloth`/`peft` installed so
dataset schema, hyperparameters, and GGUF export steps can be validated anywhere.
"""

import argparse
import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = REPO_ROOT / "personal" / "models" / "nexus_lora_train.json"
DEFAULT_OUT = REPO_ROOT / "personal" / "models" / "nexus_lora_out"


def _has_pkg(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _validate_dataset(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    examples = data.get("examples") or []
    assert isinstance(examples, list) and len(examples) >= 20, f"Too few examples: {len(examples)}"
    for i, ex in enumerate(examples):
        msgs = ex.get("messages") or []
        roles = [m.get("role") for m in msgs]
        assert "user" in roles and "assistant" in roles, f"Example {i} missing user/assistant"
    return {"ok": True, "count": len(examples), "by_task": data.get("by_task", {})}


def main() -> int:
    ap = argparse.ArgumentParser(description="Train a NexusOS QLoRA adapter on a small Instruct Qwen model")
    ap.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-seq-len", type=int, default=1024)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch-size", type=int, default=1)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--quant-export", default="q4_k_m")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    ds_stats = _validate_dataset(args.dataset)
    pkgs = {p: _has_pkg(p) for p in ("torch", "transformers", "peft", "trl", "datasets", "unsloth")}

    plan = {
        "mode": "dry_run" if args.dry_run else "train",
        "base_model": args.base_model,
        "dataset": ds_stats,
        "hyperparams": {
            "load_in_4bit": True,
            "max_seq_len": args.max_seq_len,
            "lora_r": args.lora_r,
            "lora_alpha": args.lora_r * 2,
            "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
            "epochs": args.epochs,
            "per_device_train_batch_size": args.batch_size,
            "gradient_accumulation_steps": args.grad_accum,
            "learning_rate": args.lr,
            "optim": "adamw_8bit",
            "quant_export": args.quant_export,
        },
        "out_dir": str(args.out_dir),
        "packages_present": pkgs,
    }

    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return 0

    missing = [k for k, v in pkgs.items() if not v]
    if missing:
        print(json.dumps({"ok": False, "error": f"Missing training packages: {missing}", "plan": plan}, indent=2))
        return 2

    # Real 4-bit QLoRA training path (executes when torch + unsloth + CUDA are installed)
    from datasets import Dataset  # type: ignore
    from trl import SFTConfig, SFTTrainer  # type: ignore
    from unsloth import FastLanguageModel  # type: ignore

    raw = json.loads(args.dataset.read_text(encoding="utf-8"))
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.base_model,
        max_seq_length=args.max_seq_len,
        load_in_4bit=True,
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_r,
        target_modules=plan["hyperparams"]["target_modules"],
        lora_alpha=args.lora_r * 2,
        lora_dropout=0.0,
        bias="none",
        use_gradient_checkpointing="unsloth",
    )

    texts = [
        tokenizer.apply_chat_template(ex["messages"], tokenize=False, add_generation_prompt=False)
        for ex in raw["examples"]
    ]
    train_ds = Dataset.from_dict({"text": texts})

    args.out_dir.mkdir(parents=True, exist_ok=True)
    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=train_ds,
        args=SFTConfig(
            output_dir=str(args.out_dir),
            per_device_train_batch_size=args.batch_size,
            gradient_accumulation_steps=args.grad_accum,
            num_train_epochs=args.epochs,
            learning_rate=args.lr,
            optim="adamw_8bit",
            logging_steps=1,
            report_to="none",
        ),
    )
    trainer.train()
    model.save_pretrained_gguf(str(args.out_dir), tokenizer, quantization_method=args.quant_export)
    print(json.dumps({"ok": True, "exported_to": str(args.out_dir), "quant": args.quant_export}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
