from __future__ import annotations

"""
L6 4-Loop Safe Self-Evolution Engine (zero blind online weight updates).

Combines proven patterns from your own ecosystem:
1. Parameterized Recipe Cache (`~15 ms`, `0` LLM tokens on repeat commands; invalidates after 2 failures).
2. Per-Task Efficiency & UCB1 Router (from OpenGen `UniversalQualityHarness`: logs latency, RAM,
   tokens, retries, success with `0.85` decay; zero exploration on risky actions).
3. Mistake Memory (`personal/training/mistake_memory.json`: `<80`-token past-fix hint before retry).
4. Redacted Evolution Queue (`personal/training/evolution_queue.jsonl`) feeding offline
   champion-challenger LoRA refreshes (from `Return_ai` `champion_challenger`).
"""

import json
import math
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.hooks import redact_secrets, sha256_text

_NON_EXPLORABLE_TASKS = frozenset({"print_pdf", "print_file", "delete_file", "send_message", "approval"})


def _normalize_cmd(cmd: str) -> str:
    txt = re.sub(r"[^a-z0-9+ ]+", " ", (cmd or "").lower())
    return re.sub(r"\s+", " ", txt).strip()


class EvolutionEngine:
    def __init__(self, vault_root: Path, *, decay: float = 0.85) -> None:
        self.vault_root = vault_root
        self.decay = float(decay)
        self.db_path = vault_root / "db" / "evolution.db"
        self.mistake_path = vault_root / "training" / "mistake_memory.json"
        self.queue_path = vault_root / "training" / "evolution_queue.jsonl"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.mistake_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=10.0)
        con.row_factory = sqlite3.Row
        return con

    def _init_db(self) -> None:
        with self._conn() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS recipe_cache (
                    cmd_key TEXT PRIMARY KEY,
                    command_sample TEXT NOT NULL,
                    plan_json TEXT NOT NULL,
                    hits INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    avg_latency_ms REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS route_stats (
                    task_kind TEXT NOT NULL,
                    backend TEXT NOT NULL,
                    pulls REAL NOT NULL DEFAULT 0,
                    reward_sum REAL NOT NULL DEFAULT 0,
                    avg_latency_ms REAL NOT NULL DEFAULT 0,
                    avg_ram_mb REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (task_kind, backend)
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    task_kind TEXT NOT NULL,
                    backend TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    ram_mb REAL NOT NULL,
                    tokens_used INTEGER NOT NULL,
                    retries INTEGER NOT NULL
                )
                """
            )
            con.commit()

    # --- Loop 1: Parameterized Recipe Cache (0 LLM tokens on repeat commands) ---
    def cache_recipe(self, command: str, plan: Dict[str, Any], *, latency_ms: float = 0.0) -> None:
        key = _normalize_cmd(command)
        if not key or not isinstance(plan, dict) or not plan.get("mode"):
            return
        safe_cmd, _ = redact_secrets(command)
        with self._lock, self._conn() as con:
            con.execute(
                """
                INSERT INTO recipe_cache (cmd_key, command_sample, plan_json, hits, failures, avg_latency_ms, updated_at)
                VALUES (?, ?, ?, 1, 0, ?, ?)
                ON CONFLICT(cmd_key) DO UPDATE SET
                    plan_json = excluded.plan_json,
                    hits = recipe_cache.hits + 1,
                    failures = 0,
                    avg_latency_ms = 0.7 * recipe_cache.avg_latency_ms + 0.3 * excluded.avg_latency_ms,
                    updated_at = excluded.updated_at
                """,
                (key, safe_cmd[:200], json.dumps(plan, ensure_ascii=False), float(latency_ms), time.time()),
            )
            con.commit()

    def lookup_recipe(self, command: str) -> Optional[Dict[str, Any]]:
        key = _normalize_cmd(command)
        if not key:
            return None
        with self._lock, self._conn() as con:
            row = con.execute("SELECT * FROM recipe_cache WHERE cmd_key = ?", (key,)).fetchone()
            if not row or int(row["failures"]) >= 2:
                return None
            con.execute("UPDATE recipe_cache SET hits = hits + 1, updated_at = ? WHERE cmd_key = ?", (time.time(), key))
            con.commit()
            return json.loads(row["plan_json"])

    def record_recipe_failure(self, command: str) -> None:
        key = _normalize_cmd(command)
        if not key:
            return
        with self._lock, self._conn() as con:
            con.execute(
                "UPDATE recipe_cache SET failures = failures + 1, updated_at = ? WHERE cmd_key = ?",
                (time.time(), key),
            )
            con.commit()

    # --- Loop 2: Per-Task Efficiency Telemetry & UCB1 Backend Selection ---
    def record_outcome(
        self,
        *,
        task_kind: str,
        backend: str,
        ok: bool,
        latency_ms: float,
        ram_mb: float = 0.0,
        tokens_used: int = 0,
        retries: int = 0,
    ) -> float:
        """Compute bounded efficiency reward [0, 1] and update decayed UCB1 route stats."""
        lat_pen = min(0.35, max(0.0, float(latency_ms) / 10000.0))
        ram_pen = min(0.20, max(0.0, float(ram_mb) / 2048.0))
        retry_pen = min(0.20, 0.08 * max(0, int(retries)))
        reward = max(0.0, (1.0 - lat_pen - ram_pen - retry_pen)) if ok else 0.0
        now = time.time()
        with self._lock, self._conn() as con:
            con.execute(
                "INSERT INTO telemetry (ts, task_kind, backend, ok, latency_ms, ram_mb, tokens_used, retries) VALUES (?,?,?,?,?,?,?,?)",
                (now, task_kind, backend, 1 if ok else 0, float(latency_ms), float(ram_mb), int(tokens_used), int(retries)),
            )
            row = con.execute(
                "SELECT pulls, reward_sum, avg_latency_ms, avg_ram_mb FROM route_stats WHERE task_kind = ? AND backend = ?",
                (task_kind, backend),
            ).fetchone()
            if row:
                new_pulls = float(row["pulls"]) * self.decay + 1.0
                new_sum = float(row["reward_sum"]) * self.decay + reward
                new_lat = 0.7 * float(row["avg_latency_ms"]) + 0.3 * float(latency_ms)
                new_ram = 0.7 * float(row["avg_ram_mb"]) + 0.3 * float(ram_mb)
                con.execute(
                    "UPDATE route_stats SET pulls=?, reward_sum=?, avg_latency_ms=?, avg_ram_mb=?, updated_at=? WHERE task_kind=? AND backend=?",
                    (new_pulls, new_sum, new_lat, new_ram, now, task_kind, backend),
                )
            else:
                con.execute(
                    "INSERT INTO route_stats (task_kind, backend, pulls, reward_sum, avg_latency_ms, avg_ram_mb, updated_at) VALUES (?,?,?,?,?,?,?)",
                    (task_kind, backend, 1.0, reward, float(latency_ms), float(ram_mb), now),
                )
            con.commit()
        return round(reward, 4)

    def select_backend(self, task_kind: str, candidates: List[str], *, explore: bool = True) -> str:
        """Select fastest reliable backend via UCB1 (no exploration on risky/print/destructive tasks)."""
        if not candidates:
            raise ValueError("candidates must be non-empty.")
        if len(candidates) == 1:
            return candidates[0]
        allow_explore = explore and (task_kind not in _NON_EXPLORABLE_TASKS)
        with self._conn() as con:
            rows = {
                r["backend"]: r
                for r in con.execute("SELECT * FROM route_stats WHERE task_kind = ?", (task_kind,)).fetchall()
            }
        total_pulls = sum(float(r["pulls"]) for r in rows.values()) + 1.0
        best_b = candidates[0]
        best_score = -1.0
        for b in candidates:
            r = rows.get(b)
            if r is None:
                if allow_explore:
                    return b
                score = 0.5
            else:
                pulls = max(1e-6, float(r["pulls"]))
                mean_r = float(r["reward_sum"]) / pulls
                bonus = (0.25 * math.sqrt(math.log(total_pulls + 1.0) / pulls)) if allow_explore else 0.0
                score = mean_r + bonus
            if score > best_score:
                best_score = score
                best_b = b
        return best_b

    # --- Loop 3: Mistake Memory (1-turn auto-heal hint, <80 tokens) ---
    def _load_mistakes(self) -> Dict[str, Dict[str, Any]]:
        if not self.mistake_path.exists():
            return {}
        try:
            data = json.loads(self.mistake_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def record_mistake(self, command: str, error: str, fix_hint: str) -> None:
        key = _normalize_cmd(command)
        if not key:
            return
        safe_cmd, _ = redact_secrets(command)
        safe_err, _ = redact_secrets(error)
        safe_fix, _ = redact_secrets(fix_hint)
        with self._lock:
            items = self._load_mistakes()
            items[key] = {
                "command": safe_cmd[:160],
                "error": safe_err[:160],
                "fix_hint": safe_fix[:220],
                "ts": time.time(),
            }
            # Bound file size to latest 200 entries
            if len(items) > 200:
                oldest = sorted(items.items(), key=lambda kv: kv[1].get("ts", 0))[: len(items) - 200]
                for k, _ in oldest:
                    items.pop(k, None)
            tmp = self.mistake_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.mistake_path)

    def lookup_mistake_hint(self, command: str) -> Optional[str]:
        key = _normalize_cmd(command)
        if not key:
            return None
        entry = self._load_mistakes().get(key)
        return str(entry.get("fix_hint")) if entry and entry.get("fix_hint") else None

    # --- Loop 4: Redacted Evolution Queue (feeds offline Champion-Challenger LoRA refresh) ---
    def enqueue_training_correction(
        self,
        command: str,
        bad_output: Dict[str, Any] | str,
        good_output: Dict[str, Any] | str,
    ) -> str:
        safe_cmd, _ = redact_secrets((command or "").strip())
        safe_bad, _ = redact_secrets(json.dumps(bad_output, ensure_ascii=False) if isinstance(bad_output, dict) else str(bad_output))
        safe_good, _ = redact_secrets(json.dumps(good_output, ensure_ascii=False) if isinstance(good_output, dict) else str(good_output))
        row_id = sha256_text(f"{safe_cmd}|{safe_good}")[:16]
        row = {
            "id": row_id,
            "ts": time.time(),
            "command": safe_cmd[:400],
            "bad_output": safe_bad[:800],
            "good_output": safe_good[:1200],
        }
        with self._lock:
            with self.queue_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row_id

    def pending_refresh_count(self) -> int:
        if not self.queue_path.exists():
            return 0
        return sum(1 for ln in self.queue_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())

    def status(self) -> Dict[str, Any]:
        with self._conn() as con:
            n_recipes = int(con.execute("SELECT COUNT(*) FROM recipe_cache WHERE failures < 2").fetchone()[0])
            n_telemetry = int(con.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0])
        return {
            "active_recipes": n_recipes,
            "telemetry_rows": n_telemetry,
            "mistake_entries": len(self._load_mistakes()),
            "evolution_queue_pending": self.pending_refresh_count(),
            "refresh_threshold": 50,
        }
