from __future__ import annotations

"""
One-time offline exporter converting the already-cached `sentence-transformers/all-MiniLM-L6-v2`
(~90.9 MB FP32) into a ~23 MB CPU `int8` ONNX file (`personal/models/minilm_l6_int8.onnx`)
plus its `minilm_tokenizer.json` for NexusOS's 0-VRAM Stage-1 English intent router.

Supports `--dry-run` on environments where `torch`/`transformers` are not installed.
"""

import argparse
import importlib.util
import json
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "personal" / "models" / "minilm_l6_int8.onnx"


def _find_cached_minilm() -> Path | None:
    snaps = Path.home() / ".cache" / "huggingface" / "hub" / "models--sentence-transformers--all-MiniLM-L6-v2" / "snapshots"
    if not snaps.exists():
        return None
    for child in snaps.iterdir():
        if (child / "model.safetensors").exists() and (child / "tokenizer.json").exists():
            return child
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Export cached all-MiniLM-L6-v2 to int8 ONNX for NexusOS Stage-1 routing")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    snap = _find_cached_minilm()
    pkgs = {p: importlib.util.find_spec(p) is not None for p in ("torch", "transformers", "onnxruntime", "tokenizers")}
    info = {
        "cached_snapshot": str(snap) if snap else None,
        "output_onnx": str(args.out),
        "output_tokenizer": str(args.out.with_name("minilm_tokenizer.json")),
        "packages_present": pkgs,
    }
    if args.dry_run:
        print(json.dumps({"mode": "dry_run", **info}, indent=2))
        return 0
    if snap is None:
        print(json.dumps({"ok": False, "error": "Cached all-MiniLM-L6-v2 snapshot not found.", **info}, indent=2))
        return 1
    missing = [k for k in ("torch", "transformers", "onnxruntime") if not pkgs[k]]
    if missing:
        print(json.dumps({"ok": False, "error": f"Missing export packages: {missing}", **info}, indent=2))
        return 2

    import torch  # type: ignore
    from onnxruntime.quantization import QuantType, quantize_dynamic  # type: ignore
    from transformers import AutoModel  # type: ignore

    args.out.parent.mkdir(parents=True, exist_ok=True)
    fp32_path = args.out.with_name("minilm_l6_fp32.onnx")
    model = AutoModel.from_pretrained(str(snap))
    model.eval()
    dummy_ids = torch.ones(1, 16, dtype=torch.long)
    dummy_mask = torch.ones(1, 16, dtype=torch.long)
    torch.onnx.export(
        model,
        (dummy_ids, dummy_mask),
        str(fp32_path),
        input_names=["input_ids", "attention_mask"],
        output_names=["last_hidden_state"],
        dynamic_axes={
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "last_hidden_state": {0: "batch", 1: "seq"},
        },
        opset_version=17,
    )
    quantize_dynamic(str(fp32_path), str(args.out), weight_type=QuantType.QInt8)
    fp32_path.unlink(missing_ok=True)
    shutil.copy2(snap / "tokenizer.json", args.out.with_name("minilm_tokenizer.json"))
    print(json.dumps({"ok": True, "onnx_bytes": args.out.stat().st_size, **info}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
