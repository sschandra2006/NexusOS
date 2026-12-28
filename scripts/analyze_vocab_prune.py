from __future__ import annotations

"""
Read-only Qwen GGUF vocabulary-pruning feasibility analyzer for NexusOS.

Decodes byte-level BPE tokens directly from an installed Ollama GGUF blob,
computes exact `token_embd.weight` (`Q6_K`) MiB savings for 96k / 48k targets,
and verifies how many characters in `qwen_nexus_eval.json` remain direct ASCII.
"""

import argparse
import json
import os
import struct
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EVAL = REPO_ROOT / "apps" / "api" / "tests" / "data" / "qwen_nexus_eval.json"


def _bytes_to_unicode() -> dict[str, int]:
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {chr(c): b for b, c in zip(bs, cs)}


def _read_str(f) -> str:
    n = struct.unpack("<Q", f.read(8))[0]
    return f.read(n).decode("utf-8", errors="replace")


def _skip_val(f, vtype: int) -> None:
    if vtype in (0, 1, 7):
        f.seek(1, 1)
    elif vtype in (2, 3):
        f.seek(2, 1)
    elif vtype in (4, 5, 6):
        f.seek(4, 1)
    elif vtype in (10, 11, 12):
        f.seek(8, 1)
    elif vtype == 8:
        f.seek(struct.unpack("<Q", f.read(8))[0], 1)
    elif vtype == 9:
        atype = struct.unpack("<I", f.read(4))[0]
        alen = struct.unpack("<Q", f.read(8))[0]
        if atype == 8:
            for _ in range(alen):
                f.seek(struct.unpack("<Q", f.read(8))[0], 1)
        else:
            sz = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}[atype]
            f.seek(sz * alen, 1)


def analyze_gguf(gguf_path: Path, eval_path: Path) -> dict:
    u2b = _bytes_to_unicode()
    tokens: list[str] = []
    d_model = 0
    with gguf_path.open("rb") as f:
        assert f.read(4) == b"GGUF", "Not a GGUF file"
        struct.unpack("<I", f.read(4))
        struct.unpack("<Q", f.read(8))
        n_kv = struct.unpack("<Q", f.read(8))[0]
        for _ in range(n_kv):
            k = _read_str(f)
            vt = struct.unpack("<I", f.read(4))[0]
            if k.endswith(".embedding_length"):
                d_model = struct.unpack("<I", f.read(4))[0]
            elif k == "tokenizer.ggml.tokens":
                struct.unpack("<I", f.read(4))
                alen = struct.unpack("<Q", f.read(8))[0]
                for _ in range(alen):
                    tokens.append(_read_str(f))
            else:
                _skip_val(f, vt)

    ascii_cnt = special_cnt = non_ascii_cnt = byte_frag_cnt = 0
    for t in tokens:
        if t.startswith("<|") and t.endswith("|>"):
            special_cnt += 1
            continue
        try:
            s = bytes(u2b[ch] for ch in t).decode("utf-8")
        except (UnicodeDecodeError, KeyError):
            byte_frag_cnt += 1
            continue
        if all(ord(c) < 128 for c in s):
            ascii_cnt += 1
        else:
            non_ascii_cnt += 1

    total = len(tokens)
    # Q6_K = 210 bytes per 256 elements = 0.8203125 bytes/param
    bytes_per_row = d_model * (210.0 / 256.0)
    keep_ascii_plus_safety = ascii_cnt + special_cnt + byte_frag_cnt
    save_96k_mib = max(0.0, (total - keep_ascii_plus_safety) * bytes_per_row / (1024 * 1024))
    save_48k_mib = max(0.0, (total - 48000) * bytes_per_row / (1024 * 1024))

    eval_text = eval_path.read_text(encoding="utf-8")
    non_ascii_eval_chars = sum(1 for ch in eval_text if ord(ch) >= 128)
    return {
        "gguf": str(gguf_path),
        "d_model": d_model,
        "vocab_total": total,
        "ascii_tokens": ascii_cnt,
        "special_tokens": special_cnt,
        "byte_fragment_tokens": byte_frag_cnt,
        "non_ascii_script_tokens": non_ascii_cnt,
        "q6k_savings_drop_non_ascii_mib": round(save_96k_mib, 2),
        "q6k_savings_trim_to_48k_mib": round(save_48k_mib, 2),
        "eval_non_ascii_chars": non_ascii_eval_chars,
        "eval_100pct_ascii": non_ascii_eval_chars == 0,
    }


def _find_ollama_blob(model_subpath: str) -> Path:
    base = Path(os.path.expandvars(r"%USERPROFILE%\.ollama\models"))
    manifest = json.loads((base / "manifests" / "registry.ollama.ai" / "library" / model_subpath).read_text(encoding="utf-8"))
    ml = [l for l in manifest["layers"] if l["mediaType"] == "application/vnd.ollama.image.model"][0]
    return base / "blobs" / ml["digest"].replace(":", "-")


def main() -> int:
    ap = argparse.ArgumentParser(description="Analyze Qwen GGUF vocab pruning savings for NexusOS")
    ap.add_argument("--ollama-tag", default="qwen2.5/3b")
    ap.add_argument("--gguf", type=Path, default=None)
    ap.add_argument("--eval", type=Path, default=DEFAULT_EVAL)
    args = ap.parse_args()
    gguf_path = args.gguf or _find_ollama_blob(args.ollama_tag)
    print(json.dumps(analyze_gguf(gguf_path, args.eval), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
