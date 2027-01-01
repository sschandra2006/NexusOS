from __future__ import annotations

"""
Windows-reliable QLoRA fine-tuning & CPU-safe adapter merge driver for NexusOS.

Target base models (non-thinking Instruct variants):
- `1.5b` preset -> `Qwen/Qwen2.5-1.5B-Instruct` (~2.6 GB peak VRAM, fast)
- `3b`   preset -> `Qwen/Qwen2.5-3B-Instruct`   (~3.5 GB peak VRAM, daily driver)

Backends:
- `peft` (default): standard `transformers` + `peft` + `bitsandbytes` + `trl` (works reliably on Windows CUDA!)
- `unsloth`: optional faster Linux/WSL2 backend when installed

Supports:
- JSONL (`personal/training/style_examples.jsonl`) and JSON datasets
- `--max-steps` for quick convergence smoke runs
- Mid-training GPU thermal guard (`--max-gpu-temp-c 80`)
- Safe CPU-RAM merge (`--merge`) so 4 GB VRAM never OOMs during export
- `--dry-run` validation anywhere
"""

import argparse
import gc
import importlib.util
import json
import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = REPO_ROOT / "personal" / "training" / "style_examples.jsonl"
DEFAULT_OUT = REPO_ROOT / "personal" / "models" / "nexus_personal_lora"

PRESETS = {
    "0.6b": {
        "base_model": "Qwen/Qwen3-0.6B",
        "lora_r": 16,
        "max_seq_len": 768,
        "batch_size": 1,
        "grad_accum": 8,
    },
    "1.5b": {
        "base_model": "Qwen/Qwen2.5-1.5B-Instruct",
        "lora_r": 16,
        "max_seq_len": 640,
        "batch_size": 1,
        "grad_accum": 8,
    },
    "3b": {
        "base_model": "Qwen/Qwen2.5-3B-Instruct",
        "lora_r": 16,
        "max_seq_len": 512,
        "batch_size": 1,
        "grad_accum": 16,
    },
}


def _has_pkg(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _gpu_temp_c() -> int | None:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        ).strip()
        return int(out.splitlines()[0].strip())
    except Exception:
        return None


def _load_examples(path: Path) -> tuple[list[dict], dict]:
    if path.suffix.lower() == ".jsonl":
        examples = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return examples, {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data, {}
    return list(data.get("examples") or []), dict(data.get("by_task") or {})


def _validate_dataset(path: Path) -> dict:
    examples, by_task = _load_examples(path)
    assert isinstance(examples, list) and len(examples) >= 20, f"Too few examples: {len(examples)}"
    for i, ex in enumerate(examples):
        msgs = ex.get("messages") or []
        roles = [m.get("role") for m in msgs]
        assert "user" in roles and "assistant" in roles, f"Example {i} missing user/assistant"
    if not by_task:
        counts: dict[str, int] = {}
        for ex in examples:
            t = str(ex.get("task") or "general")
            counts[t] = counts.get(t, 0) + 1
        by_task = counts
    return {"ok": True, "count": len(examples), "by_task": by_task, "format": path.suffix.lower().lstrip(".")}


def _merge_on_cpu(base_model: str, adapter_dir: Path, merged_dir: Path) -> None:
    import torch  # type: ignore
    from peft import PeftModel  # type: ignore
    from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore

    print(f"[merge] Loading base model on CPU: {base_model}", flush=True)
    merged_dir.mkdir(parents=True, exist_ok=True)
    tok = AutoTokenizer.from_pretrained(base_model)
    base = AutoModelForCausalLM.from_pretrained(
        base_model,
        torch_dtype=torch.float16,
        device_map="cpu",
        low_cpu_mem_usage=True,
    )
    model = PeftModel.from_pretrained(base, str(adapter_dir))
    model = model.merge_and_unload()
    model.save_pretrained(str(merged_dir), safe_serialization=True, max_shard_size="2GB")
    tok.save_pretrained(str(merged_dir))
    print(f"[merge] Saved merged FP16 safetensors to {merged_dir}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Train a NexusOS personal QLoRA model on a low-VRAM laptop GPU")
    ap.add_argument("--preset", choices=sorted(PRESETS.keys()), default="1.5b")
    ap.add_argument("--backend", choices=["peft", "unsloth"], default="peft")
    ap.add_argument("--base-model", default="")
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-seq-len", type=int, default=0)
    ap.add_argument("--lora-r", type=int, default=0)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--max-steps", type=int, default=-1)
    ap.add_argument("--batch-size", type=int, default=0)
    ap.add_argument("--grad-accum", type=int, default=0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--max-gpu-temp-c", type=int, default=80)
    ap.add_argument("--merge", action="store_true", help="Merge LoRA adapter into FP16 safetensors on CPU RAM after training")
    ap.add_argument("--init-adapter", type=Path, default=None, help="Optional LoRA adapter dir to continue refining from")
    ap.add_argument("--val-split", type=float, default=0.1, help="Stratified validation fraction for train/val loss overfitting tracking (0 to disable)")
    ap.add_argument("--quant-export", default="q4_k_m")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    preset = PRESETS[args.preset]
    base_model = args.base_model or preset["base_model"]
    max_seq_len = args.max_seq_len or preset["max_seq_len"]
    lora_r = args.lora_r or preset["lora_r"]
    batch_size = args.batch_size or preset["batch_size"]
    grad_accum = args.grad_accum or preset["grad_accum"]

    ds_stats = _validate_dataset(args.dataset)
    req_pkgs = ("torch", "transformers", "peft", "trl", "datasets", "bitsandbytes")
    if args.backend == "unsloth":
        req_pkgs = ("torch", "transformers", "peft", "trl", "datasets", "unsloth")
    pkgs = {p: _has_pkg(p) for p in req_pkgs}

    plan = {
        "mode": "dry_run" if args.dry_run else "train",
        "backend": args.backend,
        "preset": args.preset,
        "base_model": base_model,
        "dataset": ds_stats,
        "gpu_temp_c": _gpu_temp_c(),
        "max_gpu_temp_c": args.max_gpu_temp_c,
        "hyperparams": {
            "load_in_4bit": True,
            "max_seq_len": max_seq_len,
            "lora_r": lora_r,
            "lora_alpha": lora_r * 2,
            "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
            "epochs": args.epochs,
            "max_steps": args.max_steps,
            "per_device_train_batch_size": batch_size,
            "gradient_accumulation_steps": grad_accum,
            "learning_rate": args.lr,
            "lr_scheduler_type": "cosine",
            "warmup_ratio": 0.05,
            "packing": False,
            "optim": "paged_adamw_8bit",
            "quant_export": args.quant_export,
        },
        "out_dir": str(args.out_dir),
        "merge_on_cpu": bool(args.merge),
        "packages_present": pkgs,
    }

    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return 0

    cur_temp = _gpu_temp_c()
    if cur_temp is not None and cur_temp > args.max_gpu_temp_c:
        print(json.dumps({"ok": False, "error": f"GPU temp {cur_temp}C exceeds limit {args.max_gpu_temp_c}C."}, indent=2))
        return 3

    missing = [k for k, v in pkgs.items() if not v]
    if missing:
        print(json.dumps({"ok": False, "error": f"Missing training packages: {missing}", "plan": plan}, indent=2))
        return 2

    import torch  # type: ignore
    from datasets import Dataset  # type: ignore
    from transformers import TrainerCallback  # type: ignore
    from trl import SFTConfig, SFTTrainer  # type: ignore

    if not torch.cuda.is_available():
        print(json.dumps({"ok": False, "error": "CUDA GPU not visible to PyTorch. Install CUDA-enabled torch wheel."}, indent=2))
        return 4

    class ThermalGuardCallback(TrainerCallback):
        def __init__(self, max_c: int) -> None:
            self.max_c = max_c

        def on_step_end(self, _args, state, control, **_kwargs):
            if state.global_step % 5 != 0:
                return control
            t = _gpu_temp_c()
            if t is not None and t >= self.max_c:
                print(f"[thermal] GPU hit {t}C (>= {self.max_c}C), cooling 20s...", flush=True)
                time.sleep(20)
                t2 = _gpu_temp_c()
                if t2 is not None and t2 >= self.max_c + 4:
                    print(f"[thermal] Still hot ({t2}C), stopping cleanly to save checkpoint.", flush=True)
                    control.should_save = True
                    control.should_training_stop = True
            return control

    examples, _ = _load_examples(args.dataset)
    adapter_dir = args.out_dir / "adapter"
    args.out_dir.mkdir(parents=True, exist_ok=True)
    use_bf16 = bool(torch.cuda.is_bf16_supported())
    compute_dtype = torch.bfloat16 if use_bf16 else torch.float16

    if args.backend == "unsloth":
        from unsloth import FastLanguageModel  # type: ignore

        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=base_model,
            max_seq_length=max_seq_len,
            load_in_4bit=True,
        )
        model = FastLanguageModel.get_peft_model(
            model,
            r=lora_r,
            target_modules=plan["hyperparams"]["target_modules"],
            lora_alpha=lora_r * 2,
            lora_dropout=0.05,
            bias="none",
            use_gradient_checkpointing="unsloth",
        )
    else:
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig  # type: ignore

        bnb_cfg = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=compute_dtype,
        )
        tokenizer = AutoTokenizer.from_pretrained(base_model)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token
        tokenizer.padding_side = "right"

        model = AutoModelForCausalLM.from_pretrained(
            base_model,
            quantization_config=bnb_cfg,
            device_map={"": 0},
            low_cpu_mem_usage=True,
            torch_dtype=compute_dtype,
        )
        model.config.use_cache = False
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
        if args.init_adapter is not None:
            if not (args.init_adapter / "adapter_model.safetensors").exists():
                raise FileNotFoundError(f"--init-adapter missing adapter_model.safetensors: {args.init_adapter}")
            from peft import PeftModel  # type: ignore

            print(f"[train] Continuing LoRA from existing adapter: {args.init_adapter}", flush=True)
            model = PeftModel.from_pretrained(model, str(args.init_adapter), is_trainable=True)
        else:
            lora_cfg = LoraConfig(
                r=lora_r,
                lora_alpha=lora_r * 2,
                lora_dropout=0.05,
                bias="none",
                task_type="CAUSAL_LM",
                target_modules=plan["hyperparams"]["target_modules"],
            )
            model = get_peft_model(model, lora_cfg)
        model.print_trainable_parameters()

    # Build assistant-only masked tokenized dataset (labels = -100 for all non-assistant tokens!)
    # Prevents memorizing static <tools> boilerplate & preserves base Qwen2.5 world knowledge.
    records = []
    over = 0
    zero_supervised = 0
    lengths = []
    def _render_template(msgs_list, add_gen: bool) -> str:
        try:
            return tokenizer.apply_chat_template(
                msgs_list,
                tokenize=False,
                add_generation_prompt=add_gen,
                enable_thinking=False,
            )
        except TypeError:
            return tokenizer.apply_chat_template(
                msgs_list,
                tokenize=False,
                add_generation_prompt=add_gen,
            )

    for ex in examples:
        msgs = ex["messages"]
        assert msgs and msgs[-1]["role"] == "assistant", "Each example must end with an assistant turn"
        prompt_text = _render_template(msgs[:-1], True)
        full_text = _render_template(msgs, False)
        prompt_ids = tokenizer.encode(prompt_text, add_special_tokens=False)
        full_ids = tokenizer.encode(full_text, add_special_tokens=False)
        lengths.append(len(full_ids))
        if len(full_ids) > max_seq_len:
            over += 1
            full_ids = full_ids[:max_seq_len]
        p_len = min(len(prompt_ids), len(full_ids))
        labels = ([-100] * p_len) + full_ids[p_len:]
        if all(x == -100 for x in labels):
            zero_supervised += 1
            continue
        records.append({
            "task": str(ex.get("task") or "general"),
            "group_key": str(ex.get("group_key") or ""),
            "input_ids": full_ids,
            "attention_mask": [1] * len(full_ids),
            "labels": labels,
        })

    # Group-aware stratified train/val split (zero prefix-augmented base command leakage!)
    import random as _rnd
    import re as _re

    def _fallback_group_key(ex_row: dict) -> str:
        gk = str(ex_row.get("group_key") or "").strip()
        if gk:
            return gk
        raw_user = ""
        for _m in (ex_row.get("messages") or []):
            if _m.get("role") == "user":
                raw_user = str(_m.get("content") or "")
                break
        cleaned = _re.sub(r"\s+", " ", _re.sub(r"[^a-z0-9+ ]+", " ", raw_user.lower())).strip()
        return _re.sub(r"^(?:(?:hey nexus|nexus|please|can you|could you|um|uh|okay|yo|ok)\s+)+", "", cleaned).strip()

    for r, ex in zip(records, examples):
        r["group_key"] = _fallback_group_key(ex)

    rng_split = _rnd.Random(42)
    train_records, val_records = [], []
    if args.val_split > 0.0 and len(records) >= 40:
        by_t: dict[str, dict[str, list[dict]]] = {}
        for r in records:
            by_t.setdefault(r["task"], {}).setdefault(r["group_key"], []).append(r)
        for _t, groups_map in sorted(by_t.items()):
            gkeys = sorted(groups_map.keys())
            rng_split.shuffle(gkeys)
            n_val_groups = max(1, int(round(len(gkeys) * args.val_split))) if len(gkeys) >= 8 else 0
            val_gset = set(gkeys[:n_val_groups])
            for gk in gkeys:
                if gk in val_gset:
                    val_records.extend(groups_map[gk])
                else:
                    train_records.extend(groups_map[gk])
    else:
        train_records = records

    tr_g = {r["group_key"] for r in train_records}
    val_g = {r["group_key"] for r in val_records}
    val_overlap = len(tr_g & val_g)

    sup_toks = sum(sum(1 for x in r["labels"] if x != -100) for r in records)
    tot_toks = sum(len(r["input_ids"]) for r in records)
    print(
        f"[dataset] total={len(records)} train={len(train_records)} val={len(val_records)} "
        f"val_group_overlap={val_overlap} "
        f"tokens min={min(lengths)} p50={sorted(lengths)[len(lengths)//2]} "
        f"max={max(lengths)} >max_seq_len({max_seq_len})={over} zero_sup={zero_supervised} "
        f"assistant_only_ratio={round(sup_toks / max(1, tot_toks), 3)}",
        flush=True,
    )
    if val_overlap > 0:
        raise RuntimeError(f"Group-aware val split failed: {val_overlap} overlapping groups!")
    if over > 0:
        print(f"[dataset] WARNING: {over} rows exceeded max_seq_len={max_seq_len}", flush=True)

    train_ds = Dataset.from_list([{k: v for k, v in r.items() if k not in {"task", "group_key"}} for r in train_records])
    val_ds = Dataset.from_list([{k: v for k, v in r.items() if k not in {"task", "group_key"}} for r in val_records]) if val_records else None

    from transformers import Trainer, TrainingArguments  # type: ignore

    pad_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id)

    def _collate(batch):
        max_len = max(len(x["input_ids"]) for x in batch)
        input_ids, attn_mask, labels = [], [], []
        for x in batch:
            pad_n = max_len - len(x["input_ids"])
            input_ids.append(x["input_ids"] + [pad_id] * pad_n)
            attn_mask.append(x["attention_mask"] + [0] * pad_n)
            labels.append(x["labels"] + [-100] * pad_n)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attn_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }

    use_eval = val_ds is not None and args.max_steps < 0
    train_args = TrainingArguments(
        output_dir=str(args.out_dir / "checkpoints"),
        per_device_train_batch_size=batch_size,
        per_device_eval_batch_size=batch_size,
        gradient_accumulation_steps=grad_accum,
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        learning_rate=args.lr,
        weight_decay=0.01,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        optim="paged_adamw_8bit",
        fp16=not use_bf16,
        bf16=use_bf16,
        logging_steps=5 if args.max_steps < 0 else 1,
        eval_strategy="epoch" if use_eval else "no",
        prediction_loss_only=True,
        save_strategy="epoch" if args.max_steps < 0 else "no",
        save_total_limit=2,
        save_only_model=True,
        report_to="none",
        remove_unused_columns=False,
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
    )

    class MaskedLMHeadTrainer(Trainer):
        """Projects lm_head ONLY onto supervised (labels != -100) tokens.

        Mathematically identical cross-entropy loss & gradients, but slashes peak VRAM
        and lm_head compute by ~15-20x on Qwen2.5's 151,936-token vocabulary when
        training with assistant-only loss masking on a low-VRAM laptop GPU.
        """

        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            labels = inputs["labels"]
            input_ids = inputs["input_ids"]
            attention_mask = inputs.get("attention_mask")
            base = model.get_base_model() if hasattr(model, "get_base_model") else model
            outputs = base.model(
                input_ids=input_ids,
                attention_mask=attention_mask,
                use_cache=False,
                return_dict=True,
            )
            hidden = outputs.last_hidden_state[:, :-1, :]
            shift_labels = labels[:, 1:]
            valid = shift_labels != -100
            if not valid.any():
                loss = hidden.sum() * 0.0
                return (loss, outputs) if return_outputs else loss
            active_logits = base.lm_head(hidden[valid])
            if model.training and num_items_in_batch is not None:
                denom = num_items_in_batch.to(active_logits.device) if hasattr(num_items_in_batch, "to") else num_items_in_batch
                loss = torch.nn.functional.cross_entropy(
                    active_logits.float(),
                    shift_labels[valid],
                    reduction="sum",
                ) / denom
            else:
                loss = torch.nn.functional.cross_entropy(
                    active_logits.float(),
                    shift_labels[valid],
                    reduction="mean",
                )
                if model.training and self.args.gradient_accumulation_steps > 1:
                    loss = loss / self.args.gradient_accumulation_steps
            return (loss, outputs) if return_outputs else loss

    t0 = time.time()
    trainer = MaskedLMHeadTrainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        eval_dataset=val_ds if use_eval else None,
        data_collator=_collate,
        callbacks=[ThermalGuardCallback(args.max_gpu_temp_c)],
    )
    train_out = trainer.train()
    elapsed_min = round((time.time() - t0) / 60.0, 2)

    eval_history = [
        {"epoch": h.get("epoch"), "step": h.get("step"), "eval_loss": round(float(h["eval_loss"]), 4)}
        for h in trainer.state.log_history
        if "eval_loss" in h
    ]
    train_loss_curve = [
        {"epoch": h.get("epoch"), "step": h.get("step"), "loss": round(float(h["loss"]), 4)}
        for h in trainer.state.log_history
        if "loss" in h
    ]
    final_eval_loss = eval_history[-1]["eval_loss"] if eval_history else None
    final_train_step_loss = train_loss_curve[-1]["loss"] if train_loss_curve else None
    overfit_gap = (
        round(final_eval_loss - final_train_step_loss, 4)
        if (final_eval_loss is not None and final_train_step_loss is not None)
        else None
    )

    adapter_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))

    meta = {
        "ok": True,
        "preset": args.preset,
        "backend": args.backend,
        "base_model": base_model,
        "examples": len(examples),
        "train_rows": len(train_records),
        "val_rows": len(val_records),
        "train_loss": getattr(train_out, "training_loss", None),
        "final_train_step_loss": final_train_step_loss,
        "final_eval_loss": final_eval_loss,
        "overfit_gap": overfit_gap,
        "eval_history": eval_history,
        "train_loss_curve": train_loss_curve,
        "global_step": getattr(train_out, "global_step", None),
        "elapsed_min": elapsed_min,
        "peak_vram_mib": round(torch.cuda.max_memory_allocated() / (1024 * 1024), 1),
        "adapter_dir": str(adapter_dir),
    }

    del trainer, model
    gc.collect()
    torch.cuda.empty_cache()

    if args.merge:
        if args.backend == "unsloth":
            print("[merge] Skipping CPU merge for unsloth backend; use Unsloth save_pretrained_gguf or re-run merge via peft.", flush=True)
        else:
            merged_dir = args.out_dir / "merged"
            _merge_on_cpu(base_model, adapter_dir, merged_dir)
            meta["merged_dir"] = str(merged_dir)

    (args.out_dir / "train_summary.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
