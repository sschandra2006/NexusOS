from __future__ import annotations

"""
Outbound-only Cloud Store-and-Forward Mobile Relay Sync Client for NEXUS Desktop.

Security model:
- Zero inbound firewall ports opened on your PC.
- Zero AI models or vault secrets stored in the cloud.
- Every pulled command executes through NEXUS Desktop's local Policy Gate:
  * CRITICAL patterns are always blocked / held for physical PC confirmation.
  * Expired commands (past TTL) are marked `expired` and skipped.
  * Time-sensitive GUI/app actions older than `stale_gui_sec` (default 30 min) are
    held as `needs_desktop` so booting your laptop won't unexpectedly hijack focus.
  * Safe read/draft/chat commands auto-run and push replies back to the relay.
  * Deduplicated strictly by `cloud_id` in local SQLite (`RemoteCommand`).
"""

import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import httpx
from sqlmodel import Session, select

from app.graph.planner import is_multistep_browser_command
from app.live.local_actions import (
    classify_action_with_ollama,
    execute_safe_local_action,
    parse_safe_local_action,
)
from app.models.db import ChatMessage, RemoteCommand, utc_now_iso
from app.voice.stt import clean_dictation_text


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        raw = ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _is_expired(expires_at: Optional[str]) -> bool:
    dt = _parse_iso(expires_at)
    return dt is not None and dt < datetime.now(timezone.utc)


def _age_seconds(created_at: Optional[str]) -> float:
    dt = _parse_iso(created_at)
    if dt is None:
        return 0.0
    return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds())


class CloudRelaySync:
    def __init__(self, container) -> None:
        self.container = container
        self._lock = threading.Lock()
        self.last_sync_at: Optional[str] = None
        self.last_error: str = ""
        self.last_pulled_count: int = 0
        self.total_processed: int = 0

    def _relay_creds(self) -> tuple[str, str]:
        url = (self.container.settings.nexus_relay_url or "").strip().rstrip("/")
        tok = (self.container.settings.nexus_relay_token or "").strip()
        if not tok:
            tok = (self.container.secrets.keyring.get_secret("nexus_relay_token") or "").strip()
        return url, tok

    def is_configured(self) -> bool:
        url, tok = self._relay_creds()
        return bool(url and tok and url.startswith(("https://", "http://")))

    def status(self) -> Dict[str, Any]:
        url, tok = self._relay_creds()
        return {
            "configured": self.is_configured(),
            "relay_url": url,
            "has_token": bool(tok),
            "poll_sec": int(getattr(self.container.settings, "nexus_relay_poll_sec", 20)),
            "stale_gui_sec": int(getattr(self.container.settings, "nexus_relay_stale_gui_sec", 1800)),
            "last_sync_at": self.last_sync_at,
            "last_error": self.last_error,
            "last_pulled_count": self.last_pulled_count,
            "total_processed": self.total_processed,
        }

    def _headers(self, token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def send_heartbeat(self, state: str = "idle") -> bool:
        url, tok = self._relay_creds()
        if not (url and tok):
            return False
        try:
            rt = self.container.llm.ollama_runtime_status()
            payload = {
                "desktop_id": "primary",
                "status": state,
                "active_model": self.container.settings.ollama_model if rt.get("loaded_models") else "idle",
                "vram_mb": 2236 if rt.get("loaded_models") else 0,
                "last_seen_at": utc_now_iso(),
            }
            with httpx.Client(timeout=8.0) as client:
                r = client.post(f"{url}/api/relay/heartbeat", json=payload, headers=self._headers(tok))
                return r.status_code < 300
        except Exception as exc:
            self.last_error = f"heartbeat_failed: {str(exc)[:120]}"
            return False

    def _post_result(self, cloud_id: str, status: str, reply: str, provider: str, route: str) -> None:
        url, tok = self._relay_creds()
        if not (url and tok and cloud_id):
            return
        try:
            with httpx.Client(timeout=10.0) as client:
                client.post(
                    f"{url}/api/relay/commands/{cloud_id}/result",
                    json={
                        "status": status,
                        "result_summary": (reply or "")[:1500],
                        "provider": provider,
                        "decision_route": route,
                        "finished_at": utc_now_iso(),
                    },
                    headers=self._headers(tok),
                )
        except Exception as exc:
            self.last_error = f"result_post_failed: {str(exc)[:120]}"

    def _save_chat(
        self,
        session: Session,
        role: str,
        content: str,
        source: str,
        provider: str = "",
        status: str = "completed",
        route: str = "",
        remote_command_id: Optional[int] = None,
    ) -> None:
        if not (content or "").strip():
            return
        session.add(
            ChatMessage(
                session_id="mobile_queue",
                source=source,
                role=role,
                content=content.strip()[:2000],
                provider=provider,
                status=status,
                decision_route=route,
                remote_command_id=remote_command_id,
            )
        )

    def _process_one(self, item: Dict[str, Any], is_start_check: bool) -> Dict[str, Any]:
        cloud_id = str(item.get("id") or "").strip()
        raw_cmd = str(item.get("command_text") or "").strip()
        cmd = clean_dictation_text(raw_cmd)
        device_id = str(item.get("device_id") or "mobile")[:80]
        created_at = item.get("created_at")
        expires_at = item.get("expires_at")
        stale_gui_sec = int(getattr(self.container.settings, "nexus_relay_stale_gui_sec", 1800))

        with Session(self.container.engine) as session:
            # At-most-once idempotency guard
            if cloud_id:
                existing = session.exec(select(RemoteCommand).where(RemoteCommand.cloud_id == cloud_id)).first()
                if existing:
                    self._post_result(
                        cloud_id,
                        existing.status,
                        existing.result_summary,
                        "idempotent_replay",
                        "cached",
                    )
                    return {"cloud_id": cloud_id, "status": existing.status, "deduped": True}

            if not cmd:
                self._post_result(cloud_id, "failed", "Empty command ignored.", "validation", "empty")
                return {"cloud_id": cloud_id, "status": "failed"}

            row = RemoteCommand(
                source="mobile_queue",
                cloud_id=cloud_id or None,
                device_id=device_id,
                command_text=cmd,
                target_project="start_check" if is_start_check else "relay_poll",
                status="running",
                expires_at=expires_at,
            )
            session.add(row)
            session.commit()
            session.refresh(row)

            # Expired TTL guard
            if _is_expired(expires_at):
                reply = "Command expired before Desktop came online."
                status, provider, route = "expired", "policy_gate", "expired"
            else:
                action = parse_safe_local_action(cmd)
                multistep = is_multistep_browser_command(cmd)
                harness_res = self.container.decision.route_command(
                    command=cmd,
                    context_spans=[],
                    has_deterministic_action=(action is not None and action.get("kind") != "blocked") or multistep,
                    source="mobile_queue",
                )
                route = harness_res.final_route
                age_sec = _age_seconds(created_at)
                is_gui_action = bool(action and action.get("kind") != "blocked") or multistep or route == "desktop_control"

                if route == "unsafe_block" or (action and action.get("kind") == "blocked"):
                    reply = f"Blocked by Desktop safety policy: {(action or {}).get('reason') or harness_res.decision.reason}"
                    status, provider = "blocked", "policy_gate"
                elif is_gui_action and age_sec > stale_gui_sec:
                    mins = int(age_sec // 60)
                    reply = f"Queued {mins}m ago — held for 1-click confirmation on Desktop so your screen isn't hijacked."
                    status, provider = "needs_desktop", "freshness_gate"
                elif multistep:
                    gres = self.container.graph.run_command(cmd, dry_run=False, source="mobile_queue")
                    reply = str(gres.get("message") or "Browser workflow finished.")
                    status = "completed" if gres.get("ok") else str(gres.get("status") or "failed")
                    provider = "step_graph_playwright"
                elif action is not None:
                    out = execute_safe_local_action(action)
                    reply = str(out.get("message") or "Done.")
                    status = "completed" if out.get("executed") else "blocked"
                    provider = "local_action" if out.get("executed") else "policy_gate"
                elif route == "local_action" and harness_res.escalated_to_system2:
                    classified = classify_action_with_ollama(self.container.llm, cmd)
                    if classified and classified.get("kind") == "clarify":
                        reply = str(classified.get("message") or "Please specify which app or task.")
                        status, provider = "completed", "ollama_clarify"
                    elif classified and classified.get("kind") in {"open_url", "open_app", "open_desktop_app"}:
                        if age_sec > stale_gui_sec:
                            mins = int(age_sec // 60)
                            reply = f"Queued {mins}m ago — held for confirmation on Desktop."
                            status, provider = "needs_desktop", "freshness_gate"
                        else:
                            out = execute_safe_local_action(classified)
                            reply = str(out.get("message") or "Done.")
                            status = "completed" if out.get("executed") else "blocked"
                            provider = "local_action" if out.get("executed") else "policy_gate"
                    else:
                        llm_res = self.container.llm.generate(
                            prompt=cmd,
                            system_prompt="You are NEXUS Desktop replying concisely (1–3 sentences) to a queued phone command.",
                            fallback_text="Desktop received the command, but no local LLM is reachable.",
                        )
                        reply = llm_res["text"]
                        provider = llm_res["provider"]
                        status = "completed" if provider not in {"offline", "gemini_error", "gemini_unavailable"} else "failed"
                elif route == "desktop_control":
                    reply = "UI control command queued — confirm directly on your PC Dashboard."
                    status, provider = "needs_desktop", "desktop_router"
                else:
                    llm_res = self.container.llm.generate(
                        prompt=cmd,
                        system_prompt="You are NEXUS Desktop replying concisely (1–3 sentences) to a queued phone command.",
                        fallback_text="Desktop received the command, but no local LLM is reachable.",
                    )
                    reply = llm_res["text"]
                    provider = llm_res["provider"]
                    status = "completed" if provider not in {"offline", "gemini_error", "gemini_unavailable"} else "failed"

            row.status = status
            row.result_summary = (reply or "")[:1500]
            row.finished_at = utc_now_iso()
            session.add(row)
            self._save_chat(session, "user", cmd, "mobile_queue", route=route, remote_command_id=row.id)
            self._save_chat(session, "assistant", reply, "mobile_queue", provider=provider, status=status, route=route, remote_command_id=row.id)
            session.commit()

            self.container.vault.append_audit(
                "mobile_queue_processed",
                {"cloud_id": cloud_id, "id": row.id, "status": status, "provider": provider, "start_check": is_start_check},
            )

        self._post_result(cloud_id, status, reply, provider, route)
        self.total_processed += 1
        return {"cloud_id": cloud_id, "id": row.id, "status": status, "provider": provider}

    def run_sync(self, is_start_check: bool = False, limit: int = 10) -> Dict[str, Any]:
        """Pull queued commands from Cloud Relay (non-blocking guard against overlapping polls)."""
        url, tok = self._relay_creds()
        if not (url and tok):
            return {"ok": False, "reason": "not_configured", "processed": []}
        if not self._lock.acquire(blocking=False):
            return {"ok": True, "reason": "sync_in_progress", "processed": []}
        try:
            self.send_heartbeat("online")
            with httpx.Client(timeout=12.0) as client:
                resp = client.get(
                    f"{url}/api/relay/pending?limit={max(1, min(25, limit))}",
                    headers=self._headers(tok),
                )
                if resp.status_code >= 300:
                    self.last_error = f"http_{resp.status_code}"
                    return {"ok": False, "reason": self.last_error, "processed": []}
                data = resp.json() if resp.content else {}
                items: List[Dict[str, Any]] = list(data.get("commands") or [])
            results = [self._process_one(it, is_start_check=is_start_check) for it in items]
            self.last_sync_at = utc_now_iso()
            self.last_error = ""
            self.last_pulled_count = len(items)
            return {"ok": True, "pulled": len(items), "processed": results, "last_sync_at": self.last_sync_at}
        except Exception as exc:
            self.last_error = str(exc)[:160]
            return {"ok": False, "reason": self.last_error, "processed": []}
        finally:
            self._lock.release()
