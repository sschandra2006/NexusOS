from __future__ import annotations

"""
L5 Persistent Heartbeat & Event-Driven WorkflowRuntime (0 LLM Tokens While Idle).

Stores workflow definitions, status transitions (`pending_confirm` -> `waiting_login` ->
`watching` -> `paused` -> `stopped`), SHA-256 processed event hashes, and hourly rate-limit
counters in SQLite inside `personal/db/workflows.db` (gitignored).
"""

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app.core.hooks import post_tool_hook, pre_tool_hook, reader_gate, sha256_text
from app.workflows.schema import WorkflowPlan


class WorkflowRuntime:
    def __init__(
        self,
        vault_root: Path,
        *,
        step_executor: Optional[Callable[[str, Dict[str, Any], Dict[str, Any]], Dict[str, Any]]] = None,
    ) -> None:
        self.vault_root = vault_root
        self.db_path = vault_root / "db" / "workflows.db"
        self.quarantine_dir = vault_root / "quarantine" / "downloads"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.quarantine_dir.mkdir(parents=True, exist_ok=True)
        self._step_executor = step_executor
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
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    plan_json TEXT NOT NULL,
                    printer_confirmed INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    last_tick_at REAL NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_events (
                    workflow_id TEXT NOT NULL,
                    event_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (workflow_id, event_hash)
                )
                """
            )
            con.commit()

    def create_workflow(self, plan: WorkflowPlan, *, dry_run: bool = False) -> Dict[str, Any]:
        """Register a validated WorkflowPlan (watch plans start in 'pending_confirm' if guarded)."""
        wf_id = f"wf_{uuid.uuid4().hex[:10]}"
        now = time.time()
        if plan.mode == "watch":
            status = "pending_confirm" if (plan.guards.require_confirm_start or dry_run) else "watching"
        else:
            status = "created"
        with self._lock, self._conn() as con:
            con.execute(
                """
                INSERT INTO workflows (id, title, mode, status, plan_json, printer_confirmed, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (wf_id, plan.title or f"{plan.mode} workflow", plan.mode, status, plan.model_dump_json(), now, now),
            )
            con.commit()
        return self.get_workflow(wf_id) or {}

    def get_workflow(self, wf_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as con:
            row = con.execute("SELECT * FROM workflows WHERE id = ?", (wf_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def list_workflows(self) -> List[Dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute("SELECT * FROM workflows ORDER BY updated_at DESC").fetchall()
        return [self._row_to_dict(r) for r in rows]

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "mode": row["mode"],
            "status": row["status"],
            "plan": json.loads(row["plan_json"]),
            "printer_confirmed": bool(row["printer_confirmed"]),
            "last_error": row["last_error"],
            "last_tick_at": row["last_tick_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def confirm_and_start(self, wf_id: str, *, confirm_printer: bool = False) -> Dict[str, Any]:
        wf = self.get_workflow(wf_id)
        if not wf:
            raise KeyError(f"Workflow '{wf_id}' not found.")
        with self._lock, self._conn() as con:
            con.execute(
                "UPDATE workflows SET status = 'watching', printer_confirmed = ?, last_error = '', updated_at = ? WHERE id = ?",
                (1 if confirm_printer else 0, time.time(), wf_id),
            )
            con.commit()
        return self.get_workflow(wf_id) or {}

    def set_status(self, wf_id: str, status: str, *, error: str = "") -> Dict[str, Any]:
        if status not in {"pending_confirm", "waiting_login", "watching", "paused", "stopped", "completed", "failed"}:
            raise ValueError(f"Invalid workflow status '{status}'.")
        with self._lock, self._conn() as con:
            con.execute(
                "UPDATE workflows SET status = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (status, error[:300], time.time(), wf_id),
            )
            con.commit()
        return self.get_workflow(wf_id) or {}

    def stop_all(self) -> int:
        with self._lock, self._conn() as con:
            cur = con.execute(
                "UPDATE workflows SET status = 'stopped', updated_at = ? WHERE status IN ('watching', 'waiting_login', 'pending_confirm')",
                (time.time(),),
            )
            con.commit()
            return int(cur.rowcount or 0)

    def _events_last_hour(self, con: sqlite3.Connection, wf_id: str) -> int:
        cutoff = time.time() - 3600.0
        row = con.execute(
            "SELECT COUNT(*) AS n FROM workflow_events WHERE workflow_id = ? AND created_at >= ?",
            (wf_id, cutoff),
        ).fetchone()
        return int(row["n"]) if row else 0

    def has_seen_event(self, wf_id: str, event_hash: str) -> bool:
        with self._conn() as con:
            row = con.execute(
                "SELECT 1 FROM workflow_events WHERE workflow_id = ? AND event_hash = ?",
                (wf_id, event_hash),
            ).fetchone()
        return row is not None

    def mark_event_seen(self, wf_id: str, event_hash: str, summary: str = "") -> None:
        with self._lock, self._conn() as con:
            con.execute(
                "INSERT OR IGNORE INTO workflow_events (workflow_id, event_hash, created_at, summary) VALUES (?, ?, ?, ?)",
                (wf_id, event_hash, time.time(), summary[:240]),
            )
            con.commit()

    def process_event(
        self,
        wf_id: str,
        event: Dict[str, Any],
        *,
        dry_run: bool = False,
        source: str = "whatsapp_message",
    ) -> Dict[str, Any]:
        """Run a workflow's `on_event_steps` deterministically (0 LLM tokens!) with full L2 safety guards."""
        wf = self.get_workflow(wf_id)
        if not wf:
            return {"ok": False, "error": f"Workflow '{wf_id}' not found."}
        if wf["status"] not in {"watching", "pending_confirm"} and not dry_run:
            return {"ok": False, "skipped": True, "reason": f"Workflow status is '{wf['status']}'."}

        plan = WorkflowPlan.model_validate(wf["plan"])
        # Privilege decoupling check: untrusted event text cannot pick arbitrary tools
        if isinstance(event.get("requested_tool"), str) and event["requested_tool"]:
            rg = reader_gate(source, event["requested_tool"])
            if not rg.allowed:
                return {"ok": False, "blocked": True, "error": rg.reason}

        event_key = str(event.get("sha256") or event.get("id") or json.dumps(event, sort_keys=True))
        event_hash = sha256_text(event_key) if len(event_key) != 64 else event_key

        if plan.guards.dedupe_sha256 and self.has_seen_event(wf_id, event_hash):
            return {"ok": True, "skipped": True, "reason": "duplicate_event_sha256", "event_hash": event_hash}

        with self._conn() as con:
            used_hr = self._events_last_hour(con, wf_id)
        if used_hr >= plan.guards.max_events_per_hour:
            return {
                "ok": False,
                "blocked": True,
                "error": f"Hourly rate limit reached ({used_hr}/{plan.guards.max_events_per_hour}).",
            }

        step_logs: List[Dict[str, Any]] = []
        ctx: Dict[str, Any] = {
            "workflow_id": wf_id,
            "quarantine_dir": str(self.quarantine_dir / wf_id),
            "event": event,
            "printer_confirmed": bool(wf["printer_confirmed"]),
            "dry_run": dry_run,
        }
        (self.quarantine_dir / wf_id).mkdir(parents=True, exist_ok=True)

        for step in plan.on_event_steps:
            merged_args = dict(step.args)
            if ctx.get("last_file_path") and "file_path" not in merged_args and step.tool in {"print_pdf", "print_file", "verify_file"}:
                merged_args["file_path"] = ctx["last_file_path"]
            if ctx["printer_confirmed"] and step.tool in {"print_pdf", "print_file"}:
                merged_args["user_confirmed_printer"] = True

            chk = pre_tool_hook(
                step.tool,
                merged_args,
                channel="local",
                max_events_per_hour=plan.guards.max_events_per_hour,
                confirm_printer=plan.guards.confirm_printer,
            )
            if not chk.allowed:
                return {"ok": False, "blocked": True, "error": chk.reason, "step": step.tool, "steps": step_logs}

            if dry_run or self._step_executor is None:
                res = {"ok": True, "dry_run": True, "tool": step.tool, "message": f"[dry-run] {step.tool}"}
            else:
                res = post_tool_hook(self._step_executor(step.tool, merged_args, ctx))
            if res.get("file_path"):
                ctx["last_file_path"] = res["file_path"]
            step_logs.append({"tool": step.tool, "ok": bool(res.get("ok")), "result": res})
            if not res.get("ok"):
                err = str(res.get("error") or res.get("message") or "step_failed")
                self.set_status(wf_id, "paused", error=err)
                return {"ok": False, "error": err, "step": step.tool, "steps": step_logs}

        self.mark_event_seen(wf_id, event_hash, summary=str(event.get("filename") or event.get("id") or "event"))
        return {"ok": True, "event_hash": event_hash, "steps": step_logs}

    def tick_folder_watchers(self, *, dry_run: bool = False) -> int:
        """Called periodically by NexusScheduler — checks active folder watchers at 0 LLM tokens."""
        processed = 0
        for wf in self.list_workflows():
            if wf["status"] != "watching":
                continue
            plan = WorkflowPlan.model_validate(wf["plan"])
            if not plan.trigger or plan.trigger.type != "folder_new_file":
                continue
            folder = Path(plan.trigger.folder)
            if not folder.exists() or not folder.is_dir():
                continue
            allowed_exts = {str(e).lower() for e in (plan.trigger.filter.get("extensions") or [".pdf"])}
            for fp in sorted(folder.iterdir()):
                if not fp.is_file() or fp.suffix.lower() not in allowed_exts:
                    continue
                res = self.process_event(
                    wf["id"],
                    {"id": str(fp), "file_path": str(fp), "filename": fp.name},
                    dry_run=dry_run,
                    source="folder_watch",
                )
                if res.get("ok") and not res.get("skipped"):
                    processed += 1
        return processed
