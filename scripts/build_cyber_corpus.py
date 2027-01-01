from __future__ import annotations

"""
Portable Zero-MCP Offline Cybersecurity Corpus Builder for NexusOS.

Builds two WAL-mode SQLite FTS5 (BM25) + json1 databases inside the user's vault:
  - `cyber_corpus_lite.db` (compact phone bundle for offline Android `.apk` use)
  - `cyber_corpus.db`      (full laptop archive, optionally ingesting local dirs of
                            MITRE ATT&CK STIX JSON, OWASP Markdown, Sigma YAML,
                            YARA rules, NVD/CVE JSON, or personal study notes!)

Strict defensive/educational/authorized-CTF scope. Zero MCP, zero hardcoded personal paths.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

from app.rag.cyber_corpus import CyberCorpusStore  # noqa: E402

SEED_PATH = REPO_ROOT / "apps" / "api" / "app" / "rag" / "data" / "cyber_seed.json"
DEFAULT_OUT_DIR = REPO_ROOT / "personal" / "db"


def _slug_id(prefix: str, key: str) -> str:
    h = hashlib.sha1(key.encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"{prefix}-{h}"


def _chunk_text(text: str, max_chars: int = 1600) -> List[str]:
    clean = "\n".join(ln.rstrip() for ln in (text or "").splitlines()).strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]
    chunks: List[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + max_chars)
        chunks.append(clean[start:end].strip())
        if end == len(clean):
            break
        start = max(0, end - 120)
    return chunks


def _ingest_stix_json(path: Path) -> Iterable[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return []
    objects = data.get("objects") if isinstance(data, dict) else None
    if not isinstance(objects, list):
        return []
    out: List[Dict[str, Any]] = []
    for obj in objects:
        if not isinstance(obj, dict) or obj.get("type") != "attack-pattern":
            continue
        if obj.get("revoked") or obj.get("x_mitre_deprecated"):
            continue
        name = str(obj.get("name") or "").strip()
        desc = str(obj.get("description") or "").strip()
        ext_id = ""
        for ref in obj.get("external_references") or []:
            if isinstance(ref, dict) and ref.get("source_name") == "mitre-attack" and ref.get("external_id"):
                ext_id = str(ref["external_id"]).strip()
                break
        if not (name and desc):
            continue
        cit = f"[MITRE-{ext_id}]" if ext_id else "[MITRE]"
        out.append({
            "id": f"mitre-{ext_id.lower()}" if ext_id else _slug_id("mitre", name),
            "title": f"{ext_id}: {name}" if ext_id else name,
            "category": "mitre",
            "source": "MITRE ATT&CK STIX",
            "citation": cit,
            "tags": ["mitre", "attack", ext_id.lower()] if ext_id else ["mitre", "attack"],
            "content": desc[:2000],
            "lite": False,
        })
    return out


def _ingest_source_dir(source_dir: Path, max_files: int = 5000) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if not source_dir.exists():
        return entries
    allowed = {".md", ".txt", ".json", ".yaml", ".yml", ".yar", ".yara"}
    seen = 0
    for fp in sorted(source_dir.rglob("*")):
        if seen >= max_files:
            break
        if not fp.is_file() or fp.suffix.lower() not in allowed:
            continue
        seen += 1
        rel = fp.relative_to(source_dir).as_posix()
        suf = fp.suffix.lower()
        if suf == ".json" and "attack" in rel.lower():
            stix = list(_ingest_stix_json(fp))
            if stix:
                entries.extend(stix)
                continue
        raw = fp.read_text(encoding="utf-8", errors="ignore").strip()
        if not raw:
            continue
        if suf in {".yar", ".yara"}:
            cat, cit = "yara", "[YARA]"
        elif suf in {".yaml", ".yml"} and ("sigma" in rel.lower() or "logsource:" in raw[:600]):
            cat, cit = "sigma", "[SIGMA]"
        elif "owasp" in rel.lower():
            cat, cit = "owasp", "[OWASP]"
        elif "cwe" in rel.lower():
            cat, cit = "cwe", "[CWE]"
        elif "ctf" in rel.lower():
            cat, cit = "ctf_notes", "[CTF]"
        else:
            cat, cit = "docs", "[LOCAL-DOC]"

        for idx, chunk in enumerate(_chunk_text(raw)):
            entries.append({
                "id": _slug_id(cat, f"{rel}#{idx}"),
                "title": f"{fp.stem}" + (f" (part {idx + 1})" if idx > 0 else ""),
                "category": cat,
                "source": rel[:120],
                "citation": cit,
                "tags": [cat, suf.lstrip(".")],
                "content": chunk,
                "lite": False,
            })
    return entries


def main() -> int:
    ap = argparse.ArgumentParser(description="Build offline SQLite FTS5 cyber_corpus DBs (Zero MCP).")
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--seed", type=Path, default=SEED_PATH)
    ap.add_argument("--source-dir", type=Path, action="append", default=[], help="Optional extra local doc/STIX/Sigma/YARA directory to ingest")
    ap.add_argument("--max-files", type=int, default=5000)
    args = ap.parse_args()

    if not args.seed.exists():
        print(f"ERROR: Seed JSON not found: {args.seed}", file=sys.stderr)
        return 1

    seed_entries = json.loads(args.seed.read_text(encoding="utf-8"))
    extra_entries: List[Dict[str, Any]] = []
    for d in args.source_dir:
        extra_entries.extend(_ingest_source_dir(d.resolve(), max_files=args.max_files))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    lite_db = args.out_dir / "cyber_corpus_lite.db"
    full_db = args.out_dir / "cyber_corpus.db"

    lite_store = CyberCorpusStore(lite_db)
    lite_items = [e for e in seed_entries if e.get("lite", True)]
    lite_n = lite_store.upsert_entries(lite_items)
    lite_stats = lite_store.stats()

    full_store = CyberCorpusStore(full_db)
    full_n = full_store.upsert_entries(list(seed_entries) + extra_entries)
    full_stats = full_store.stats()

    # Flush WAL so both DBs (especially lite bundled into Android APK assets) are self-contained single files!
    import gc
    import sqlite3
    from contextlib import closing

    del lite_store, full_store
    gc.collect()
    for db_file in (lite_db, full_db):
        with closing(sqlite3.connect(str(db_file), timeout=10.0)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            if db_file == lite_db:
                conn.execute("PRAGMA journal_mode=DELETE;")
                conn.execute("VACUUM;")
            conn.commit()
    lite_stats["size_mb"] = round(lite_db.stat().st_size / (1024 * 1024), 3)
    full_stats["size_mb"] = round(full_db.stat().st_size / (1024 * 1024), 3)

    report = {
        "ok": True,
        "mode": "local_sqlite_fts5_zero_mcp",
        "lite": {**lite_stats, "upserted": lite_n},
        "full": {**full_stats, "upserted": full_n, "extra_ingested": len(extra_entries)},
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
