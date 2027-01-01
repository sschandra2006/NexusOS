from __future__ import annotations

"""
100% Local, Zero-MCP Cybersecurity Reference Store (`SQLite WAL + FTS5 BM25 + json1`).

Replaces Context7 MCP on both Nexus Mobile (compact `cyber_corpus_lite.db`)
and Nexus Desktop (full `cyber_corpus.db`). Zero external dependencies beyond
Python stdlib `sqlite3`.
"""

import json
import re
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

_SAFE_QUERY_TOKEN_RE = re.compile(r"[a-zA-Z0-9_\-\.\+/]{2,}")


def _build_fts_query(raw_query: str) -> str:
    """Convert free-text user input into a safe FTS5 MATCH query (no syntax crashes)."""
    tokens = _SAFE_QUERY_TOKEN_RE.findall((raw_query or "").strip())
    if not tokens:
        return ""
    cleaned: List[str] = []
    seen = set()
    for tok in tokens[:12]:
        key = tok.lower()
        if key in seen:
            continue
        seen.add(key)
        # Quote tokens so hyphens/dots (e.g. CWE-79, T1059.001, A01) stay literal terms.
        escaped = tok.replace('"', "")
        if escaped:
            cleaned.append(f'"{escaped}"*')
    return " OR ".join(cleaned)


class CyberCorpusStore:
    """Thread-safe local SQLite WAL + FTS5 (BM25) + JSON1 knowledge store."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    citation TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    content TEXT NOT NULL,
                    is_lite INTEGER NOT NULL DEFAULT 1,
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_entries_category ON entries(category);

                CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
                    id UNINDEXED,
                    title,
                    category,
                    source,
                    citation,
                    tags,
                    content,
                    tokenize = 'porter unicode61'
                );
                """
            )

    def upsert_entries(self, entries: Iterable[Dict[str, Any]]) -> int:
        count = 0
        with self._lock, closing(self._connect()) as conn:
            for item in entries:
                eid = str(item.get("id") or "").strip()
                title = str(item.get("title") or "").strip()
                content = str(item.get("content") or "").strip()
                if not (eid and title and content):
                    continue
                category = str(item.get("category") or "general").strip().lower()
                source = str(item.get("source") or "").strip()
                citation = str(item.get("citation") or f"[{category.upper()}]").strip()
                raw_tags = item.get("tags") or []
                if isinstance(raw_tags, str):
                    tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
                else:
                    tags = [str(t).strip() for t in raw_tags if str(t).strip()]
                tags_json = json.dumps(tags, ensure_ascii=False)
                tags_text = " ".join(tags)
                is_lite = 1 if item.get("lite", True) else 0
                meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
                meta_json = json.dumps(meta, ensure_ascii=False)

                conn.execute(
                    """
                    INSERT INTO entries (id, title, category, source, citation, tags_json, content, is_lite, meta_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        category = excluded.category,
                        source = excluded.source,
                        citation = excluded.citation,
                        tags_json = excluded.tags_json,
                        content = excluded.content,
                        is_lite = excluded.is_lite,
                        meta_json = excluded.meta_json
                    """,
                    (eid, title, category, source, citation, tags_json, content, is_lite, meta_json),
                )
                conn.execute("DELETE FROM entries_fts WHERE id = ?", (eid,))
                conn.execute(
                    """
                    INSERT INTO entries_fts (id, title, category, source, citation, tags, content)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (eid, title, category, source, citation, tags_text, content),
                )
                count += 1
            conn.commit()
        return count

    def search(
        self,
        query: str,
        *,
        category: Optional[str] = None,
        limit: int = 6,
    ) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(20, int(limit)))
        cat = (category or "").strip().lower()
        fts_q = _build_fts_query(query)
        with self._lock, closing(self._connect()) as conn:
            if not fts_q:
                if cat:
                    rows = conn.execute(
                        "SELECT * FROM entries WHERE category = ? ORDER BY title ASC LIMIT ?",
                        (cat, safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM entries ORDER BY title ASC LIMIT ?",
                        (safe_limit,),
                    ).fetchall()
                return [self._row_to_dict(r, score=0.0) for r in rows]

            if cat and cat != "all":
                # Fetch top unfiltered BM25 candidates too so a wrong tiny-model category hint
                # (e.g. "cwe" on a Sigma YAML query) can NEVER hide the true #1 reference.
                pool = max(safe_limit * 4, 20)
                rows = conn.execute(
                    """
                    SELECT e.*, bm25(entries_fts, 0.0, 5.0, 1.5, 1.0, 2.5, 3.0, 1.0) AS rank_score
                    FROM entries_fts
                    JOIN entries e ON e.id = entries_fts.id
                    WHERE entries_fts MATCH ?
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    (fts_q, pool),
                ).fetchall()
                ranked = []
                for r in rows:
                    base_score = abs(float(r["rank_score"]))
                    boost = 1.25 if str(r["category"]).lower() == cat else 1.0
                    ranked.append((round(base_score * boost, 4), r))
                ranked.sort(key=lambda pair: pair[0], reverse=True)
                return [self._row_to_dict(r, score=s) for s, r in ranked[:safe_limit]]
            else:
                rows = conn.execute(
                    """
                    SELECT e.*, bm25(entries_fts, 0.0, 5.0, 1.5, 1.0, 2.5, 3.0, 1.0) AS rank_score
                    FROM entries_fts
                    JOIN entries e ON e.id = entries_fts.id
                    WHERE entries_fts MATCH ?
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    (fts_q, safe_limit),
                ).fetchall()

            return [self._row_to_dict(r, score=round(abs(float(r["rank_score"])), 4)) for r in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row, score: float) -> Dict[str, Any]:
        try:
            tags = json.loads(row["tags_json"] or "[]")
        except Exception:
            tags = []
        return {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "source": row["source"],
            "citation": row["citation"],
            "tags": tags,
            "content": row["content"],
            "lite": bool(row["is_lite"]),
            "score": score,
        }

    def stats(self) -> Dict[str, Any]:
        with self._lock, closing(self._connect()) as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
            lite_count = int(conn.execute("SELECT COUNT(*) FROM entries WHERE is_lite = 1").fetchone()[0])
            cat_rows = conn.execute(
                "SELECT category, COUNT(*) AS cnt FROM entries GROUP BY category ORDER BY cnt DESC, category ASC"
            ).fetchall()
        size_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "db_path": str(self.db_path),
            "exists": self.db_path.exists(),
            "total_entries": total,
            "lite_entries": lite_count,
            "size_mb": round(size_bytes / (1024 * 1024), 3),
            "categories": {r["category"]: int(r["cnt"]) for r in cat_rows},
        }


def resolve_cyber_corpus(vault_db_dir: Path) -> Optional[CyberCorpusStore]:
    """Return the richest local cyber corpus DB inside the vault (`full` -> `lite`), if present."""
    for name in ("cyber_corpus.db", "cyber_corpus_lite.db"):
        candidate = vault_db_dir / name
        if candidate.exists():
            return CyberCorpusStore(candidate)
    return None
