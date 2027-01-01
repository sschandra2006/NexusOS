from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List
from docx import Document as DocxDocument
from pypdf import PdfReader


_TOKEN_RE = re.compile(r"[a-z0-9\+\#\.]{2,}")


def tokenize(text: str) -> List[str]:
    return _TOKEN_RE.findall((text or "").lower())


def extract_text_from_file(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(file_path))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(pages).strip()
    if suffix in {".docx"}:
        doc = DocxDocument(str(file_path))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip()).strip()
    return file_path.read_text(encoding="utf-8", errors="replace").strip()


def chunk_text(text: str, chunk_size: int = 750, overlap: int = 120) -> List[str]:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if not clean:
        return []
    chunks: List[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + chunk_size)
        chunks.append(clean[start:end])
        if end == len(clean):
            break
        start = max(0, end - overlap)
    return chunks


class LocalVectorStore:
    """Lightweight persistent local retriever stored inside personal/db/vectors/."""

    def __init__(self, vectors_dir: Path) -> None:
        import threading

        self.vectors_dir = vectors_dir.resolve()
        self.vectors_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.vectors_dir / "knowledge_chunks.json"
        self._lock = threading.Lock()
        self._cache_mtime_ns: int = -1
        self._cache_records: List[Dict[str, Any]] = []
        self._cache_tokens: List[List[str]] = []
        self._cache_df: Counter[str] = Counter()
        if not self.index_path.exists():
            self.index_path.write_text("[]", encoding="utf-8")

    def _refresh_cache_unlocked(self) -> None:
        try:
            mtime_ns = self.index_path.stat().st_mtime_ns
        except OSError:
            self._cache_records = []
            self._cache_tokens = []
            self._cache_df = Counter()
            self._cache_mtime_ns = -1
            return
        if mtime_ns == self._cache_mtime_ns:
            return
        records = json.loads(self.index_path.read_text(encoding="utf-8"))
        tokens_list: List[List[str]] = []
        df: Counter[str] = Counter()
        for rec in records:
            toks = tokenize(f"{rec.get('title', '')} {rec.get('text', '')}")
            tokens_list.append(toks)
            df.update(set(toks))
        self._cache_records = records
        self._cache_tokens = tokens_list
        self._cache_df = df
        self._cache_mtime_ns = mtime_ns

    def _load(self) -> List[Dict[str, Any]]:
        with self._lock:
            self._refresh_cache_unlocked()
            return list(self._cache_records)

    def _save(self, records: List[Dict[str, Any]]) -> None:
        import os

        with self._lock:
            tmp = self.index_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.index_path)
            self._cache_mtime_ns = -1
            self._refresh_cache_unlocked()

    def upsert_document(
        self,
        source_id: str,
        title: str,
        doc_type: str,
        text: str,
        metadata: Dict[str, Any] | None = None,
    ) -> int:
        records = [r for r in self._load() if r.get("source_id") != source_id]
        chunks = chunk_text(text)
        for idx, chunk in enumerate(chunks):
            records.append(
                {
                    "chunk_id": f"{source_id}#{idx}",
                    "source_id": source_id,
                    "title": title,
                    "doc_type": doc_type,
                    "text": chunk,
                    "metadata": metadata or {},
                }
            )
        self._save(records)
        return len(chunks)

    def delete_source(self, source_id: str) -> int:
        records = self._load()
        filtered = [r for r in records if r.get("source_id") != source_id]
        removed = len(records) - len(filtered)
        if removed:
            self._save(filtered)
        return removed

    def search(self, query: str, top_k: int = 5, doc_type: str | None = None) -> List[Dict[str, Any]]:
        with self._lock:
            self._refresh_cache_unlocked()
            if doc_type:
                pairs = [
                    (rec, toks)
                    for rec, toks in zip(self._cache_records, self._cache_tokens)
                    if rec.get("doc_type") == doc_type
                ]
                records = [p[0] for p in pairs]
                doc_tokens_list = [p[1] for p in pairs]
                doc_freqs: Counter[str] = Counter()
                for toks in doc_tokens_list:
                    doc_freqs.update(set(toks))
            else:
                records = self._cache_records
                doc_tokens_list = self._cache_tokens
                doc_freqs = self._cache_df
        if not records:
            return []

        q_tokens = tokenize(query)
        if not q_tokens:
            return [
                {**r, "score": 0.0}
                for r in records[:top_k]
            ]

        n_docs = len(records)
        q_counts = Counter(q_tokens)
        scored: List[tuple[float, Dict[str, Any]]] = []

        for rec, toks in zip(records, doc_tokens_list):
            if not toks:
                continue
            d_counts = Counter(toks)
            score = 0.0
            for term, q_tf in q_counts.items():
                if term not in d_counts:
                    continue
                idf = math.log((n_docs + 1) / (doc_freqs[term] + 1)) + 1.0
                tf = 1.0 + math.log(d_counts[term])
                score += q_tf * tf * idf
            if score > 0:
                scored.append((round(score, 4), rec))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [{**rec, "score": s} for s, rec in scored[:top_k]]

    def stats(self) -> Dict[str, Any]:
        records = self._load()
        sources = {r.get("source_id") for r in records}
        return {"total_chunks": len(records), "total_sources": len(sources)}
