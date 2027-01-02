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

from concurrent.futures import ThreadPoolExecutor
import json
import mimetypes
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import httpx
from sqlmodel import Session, select

from app.core.hooks import redact_secrets
from app.desktop.app_agent import parse_in_app_command
from app.graph.planner import is_multistep_browser_command
from app.live.local_actions import (
    classify_action_with_ollama,
    execute_safe_local_action,
    parse_safe_local_action,
)
from app.mobile.crypto_e2ee import decrypt_command, encrypt_bytes, encrypt_command
from app.models.db import ChatMessage, RemoteCommand, utc_now_iso
from app.voice.stt import clean_dictation_text


_BLOCKED_SHARE_EXTS = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".msi", ".scr",
    ".com", ".pif", ".dll", ".sys", ".key", ".pem", ".pfx", ".p12", ".kdbx",
    ".env", ".sqlite", ".db",
})
_BLOCKED_NAME_HINTS = (".env", "id_rsa", "id_ed25519", "master.key", "oauth_token", "secrets")
MAX_RELAY_FILE_BYTES = 25 * 1024 * 1024


def validate_shareable_file(
    raw_path: Path,
    *,
    vault_root: Path,
    max_bytes: int = MAX_RELAY_FILE_BYTES,
) -> Tuple[bool, str, Optional[Path]]:
    """Reject secrets, executables, oversized files, and vault/secrets paths before Relay upload."""
    try:
        resolved = raw_path.expanduser().resolve(strict=True)
    except Exception:
        return False, "File does not exist or cannot be resolved.", None
    if not resolved.is_file():
        return False, "Path is not a regular file.", None

    secrets_dir = (vault_root.resolve() / "secrets")
    if resolved == secrets_dir or secrets_dir in resolved.parents:
        return False, "Blocked: files inside personal/secrets/ cannot be shared.", None

    low_name = resolved.name.lower()
    if low_name.startswith(".env") or any(h in low_name for h in _BLOCKED_NAME_HINTS):
        return False, f"Blocked sensitive filename pattern: {resolved.name}", None
    if resolved.suffix.lower() in _BLOCKED_SHARE_EXTS:
        return False, f"Blocked file extension for relay sharing: {resolved.suffix}", None

    size = resolved.stat().st_size
    if size <= 0:
        return False, "File is empty.", None
    if size > max_bytes:
        return False, f"File exceeds {round(max_bytes / (1024 * 1024), 1)} MB limit.", None
    return True, "ok", resolved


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
        self._http = httpx.Client(
            timeout=httpx.Timeout(12.0, connect=3.0),
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        )
        self._worker_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nexus-relay-job")
        self._in_flight_ids: set[str] = set()
        self._in_flight_lock = threading.Lock()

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

    def close(self) -> None:
        try:
            self._worker_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        try:
            self._http.close()
        except Exception:
            pass

    def _e2ee_key(self) -> str:
        return (self.container.secrets.keyring.get_secret("nexus_relay_e2ee_key") or "").strip()

    def upload_relay_file(self, file_path: Path, *, ttl_sec: int = 3600) -> Dict[str, Any]:
        """Upload a validated file (<= 25 MB) to Relay R2 with auto-expiry & optional AES-256-GCM E2EE."""
        url, tok = self._relay_creds()
        if not (url and tok):
            return {"ok": False, "error": "relay_not_configured"}
        safe_ttl = max(300, min(86400, int(ttl_sec or 3600)))
        mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        safe_hdr_name = re.sub(r"[^\x20-\x7e]|[\r\n\"\\/:*?<>|]", "_", file_path.name)[:120] or "file.bin"
        try:
            data = file_path.read_bytes()
            headers = {
                "Authorization": f"Bearer {tok}",
                "Content-Type": mime,
                "X-File-Name": safe_hdr_name,
                "X-TTL-Sec": str(safe_ttl),
            }
            e2ee_key = self._e2ee_key()
            enc_flag = False
            enc_nonce = ""
            if e2ee_key:
                data, enc_nonce = encrypt_bytes(data, e2ee_key)
                headers["Content-Type"] = "application/octet-stream"
                headers["X-File-Enc"] = "1"
                headers["X-File-Nonce"] = enc_nonce
                enc_flag = True
            r = self._http.post(
                f"{url}/api/relay/files",
                content=data,
                headers=headers,
                timeout=30.0,
            )
            payload = r.json() if r.content else {}
            if r.status_code >= 300:
                return {"ok": False, "status_code": r.status_code, "error": str(payload.get("error") or f"http_{r.status_code}")}
            return {"ok": True, "enc": enc_flag, "nonce": enc_nonce, **payload}
        except Exception as exc:
            self.last_error = f"file_upload_failed: {str(exc)[:120]}"
            return {"ok": False, "error": self.last_error}

    def send_heartbeat(self, state: str = "idle") -> bool:
        url, tok = self._relay_creds()
        if not (url and tok):
            return False
        try:
            rt = self.container.llm.ollama_runtime_status()
            details = rt.get("loaded_model_details") or []
            loaded = rt.get("loaded_models") or []
            active_model = "idle"
            vram_mb = 0
            if details and isinstance(details[0], dict):
                first = details[0]
                active_model = str(first.get("name") or self.container.settings.ollama_model)
                vram_bytes = int(first.get("size_vram") or 0)
                vram_mb = round(vram_bytes / (1024 * 1024)) if vram_bytes else 0
            elif loaded:
                first = loaded[0]
                if isinstance(first, dict):
                    active_model = str(first.get("name") or self.container.settings.ollama_model)
                    vram_bytes = int(first.get("size_vram") or 0)
                    vram_mb = round(vram_bytes / (1024 * 1024)) if vram_bytes else 0
                else:
                    active_model = str(first)
            elif self.container.llm.active_provider() == "meshpool":
                active_model = f"meshpool:{self.container.settings.meshpool_model or 'auto'}"
            payload = {
                "desktop_id": "primary",
                "status": state,
                "active_model": active_model,
                "vram_mb": vram_mb,
                "last_seen_at": utc_now_iso(),
            }
            r = self._http.post(f"{url}/api/relay/heartbeat", json=payload, headers=self._headers(tok), timeout=8.0)
            return r.status_code < 300
        except Exception as exc:
            self.last_error = f"heartbeat_failed: {str(exc)[:120]}"
            return False

    def _post_progress(self, cloud_id: str) -> None:
        url, tok = self._relay_creds()
        if not (url and tok and cloud_id):
            return
        try:
            self._http.post(
                f"{url}/api/relay/commands/{cloud_id}/progress",
                headers=self._headers(tok),
                timeout=6.0,
            )
        except Exception:
            pass

    def _post_result(
        self,
        cloud_id: str,
        status: str,
        reply: str,
        provider: str,
        route: str,
        attachment: Optional[Dict[str, Any]] = None,
    ) -> None:
        url, tok = self._relay_creds()
        if not (url and tok and cloud_id):
            return
        clean_reply, _ = redact_secrets((reply or "")[:3000])
        result_enc = False
        result_nonce = ""
        wire_reply = clean_reply
        e2ee_key = self._e2ee_key()
        if e2ee_key:
            try:
                wire_reply, result_nonce = encrypt_command(clean_reply, e2ee_key)
                result_enc = True
            except Exception as exc:
                self.last_error = f"result_encrypt_failed: {str(exc)[:100]}"
                wire_reply = "Reply could not be encrypted on Desktop; check E2EE key configuration."
        body: Dict[str, Any] = {
            "status": status,
            "result_summary": wire_reply,
            "result_enc": result_enc,
            "result_nonce": result_nonce,
            "provider": provider,
            "decision_route": route,
            "finished_at": utc_now_iso(),
        }
        if isinstance(attachment, dict) and attachment.get("file_id"):
            body["attachment_file_id"] = str(attachment["file_id"])
            body["attachment_filename"] = str(attachment.get("filename") or "file.bin")[:120]
            body["attachment_size_bytes"] = int(attachment.get("size_bytes") or 0)
            body["attachment_enc"] = bool(attachment.get("enc", False))
            body["attachment_nonce"] = str(attachment.get("nonce") or "")
        try:
            self._http.post(
                f"{url}/api/relay/commands/{cloud_id}/result",
                json=body,
                headers=self._headers(tok),
                timeout=10.0,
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
        replay_payload = None
        if cloud_id:
            with Session(self.container.engine) as session:
                existing = session.exec(select(RemoteCommand).where(RemoteCommand.cloud_id == cloud_id)).first()
                if existing:
                    replay_att = None
                    if existing.attachment_meta_json:
                        try:
                            parsed_att = json.loads(existing.attachment_meta_json)
                            if isinstance(parsed_att, dict) and parsed_att.get("file_id"):
                                replay_att = parsed_att
                        except Exception:
                            replay_att = None
                    replay_payload = (cloud_id, existing.status, existing.result_summary, replay_att)
        if replay_payload is not None:
            if replay_payload[3] is not None:
                self._post_result(replay_payload[0], replay_payload[1], replay_payload[2], "idempotent_replay", "cached", attachment=replay_payload[3])
            else:
                self._post_result(replay_payload[0], replay_payload[1], replay_payload[2], "idempotent_replay", "cached")
            return {"cloud_id": replay_payload[0], "status": replay_payload[1], "deduped": True}

        raw_cmd = str(item.get("command_text") or "").strip()
        payload_enc = bool(item.get("payload_enc"))
        nonce = str(item.get("nonce") or "").strip()
        e2ee_key = self._e2ee_key()
        require_e2ee = bool(getattr(self.container.settings, "nexus_relay_require_e2ee", False))
        if require_e2ee and e2ee_key and not payload_enc:
            self._post_result(cloud_id, "blocked", "Plaintext command rejected: E2EE is required.", "e2ee_gate", "e2ee_required")
            return {"cloud_id": cloud_id, "status": "blocked", "reason": "e2ee_required"}
        if payload_enc:
            if not (e2ee_key and nonce):
                self._post_result(cloud_id, "failed", "Encrypted command received but E2EE key/nonce missing.", "e2ee_gate", "missing_key")
                return {"cloud_id": cloud_id, "status": "failed", "reason": "missing_e2ee_key"}
            try:
                raw_cmd = decrypt_command(raw_cmd, nonce, e2ee_key)
            except Exception:
                self._post_result(cloud_id, "failed", "Encrypted command failed AES-256-GCM authentication.", "e2ee_gate", "bad_tag")
                return {"cloud_id": cloud_id, "status": "failed", "reason": "e2ee_auth_failed"}
        cmd = clean_dictation_text(raw_cmd)
        device_id = str(item.get("device_id") or "mobile")[:80]
        created_at = item.get("created_at")
        expires_at = item.get("expires_at")
        stale_gui_sec = int(getattr(self.container.settings, "nexus_relay_stale_gui_sec", 1800))

        if not cmd:
            self._post_result(cloud_id, "failed", "Empty command ignored.", "validation", "empty")
            return {"cloud_id": cloud_id, "status": "failed"}

        with Session(self.container.engine) as session:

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
            attachment: Optional[Dict[str, Any]] = None
            if _is_expired(expires_at):
                reply = "Command expired before Desktop came online."
                status, provider, route = "expired", "policy_gate", "expired"
            else:
                age_sec = _age_seconds(created_at)
                is_stale_gui = age_sec > stale_gui_sec
                action_probe = parse_safe_local_action(cmd)
                in_app_probe = parse_in_app_command(cmd)
                multistep_probe = is_multistep_browser_command(cmd)
                if is_stale_gui and (
                    multistep_probe
                    or in_app_probe is not None
                    or (action_probe and action_probe.get("kind") != "blocked")
                ):
                    mins = int(age_sec // 60)
                    reply = f"Queued {mins}m ago — held for 1-click confirmation on Desktop so your screen isn't hijacked."
                    status, provider, route = "needs_desktop", "freshness_gate", "freshness_gate"
                else:
                    orch_res = self.container.orchestrator.handle(
                        cmd,
                        source="mobile_queue",
                        allow_gui_actions=not is_stale_gui,
                        allow_agent_loop=not is_stale_gui,
                    )
                    reply = str(orch_res.get("reply") or "")
                    provider = str(orch_res.get("provider") or "")
                    status = str(orch_res.get("status") or "completed")
                    route = str(orch_res.get("route") or "")
                    action_res = orch_res.get("action_result") or {}
                    if is_stale_gui and (action_res.get("dry_run") or reply.startswith("[dry-run]")):
                        mins = int(age_sec // 60)
                        reply = f"Queued {mins}m ago — held for 1-click confirmation on Desktop so your screen isn't hijacked."
                        status, provider, route = "needs_desktop", "freshness_gate", "freshness_gate"
                    att = orch_res.get("attachment")
                    if isinstance(att, dict) and att.get("file_id"):
                        attachment = att

            reply_safe, _ = redact_secrets(reply or "")
            row.status = status
            row.result_summary = reply_safe[:3000]
            row.attachment_meta_json = json.dumps(attachment) if attachment else ""
            row.finished_at = utc_now_iso()
            session.add(row)
            self._save_chat(session, "user", cmd, "mobile_queue", route=route, remote_command_id=row.id)
            self._save_chat(session, "assistant", reply_safe, "mobile_queue", provider=provider, status=status, route=route, remote_command_id=row.id)
            session.commit()

            self.container.vault.append_audit(
                "mobile_queue_processed",
                {"cloud_id": cloud_id, "id": row.id, "status": status, "provider": provider, "start_check": is_start_check, "has_attachment": bool(attachment)},
            )

        if attachment is not None:
            self._post_result(cloud_id, status, reply_safe, provider, route, attachment=attachment)
        else:
            self._post_result(cloud_id, status, reply_safe, provider, route)
        self.total_processed += 1
        return {"cloud_id": cloud_id, "id": row.id, "status": status, "provider": provider, "has_attachment": bool(attachment)}

    def _run_async_job(self, item: Dict[str, Any], is_start_check: bool) -> None:
        cloud_id = str(item.get("id") or "").strip()
        try:
            self._process_one(item, is_start_check=is_start_check)
        finally:
            if cloud_id:
                with self._in_flight_lock:
                    self._in_flight_ids.discard(cloud_id)

    def run_sync(self, is_start_check: bool = False, limit: int = 10, *, sync_exec: bool = False) -> Dict[str, Any]:
        """Pull queued commands from Cloud Relay (non-blocking heartbeats during long jobs)."""
        url, tok = self._relay_creds()
        if not (url and tok):
            return {"ok": False, "reason": "not_configured", "processed": []}
        if not self._lock.acquire(blocking=False):
            return {"ok": True, "reason": "sync_in_progress", "processed": []}
        try:
            with self._in_flight_lock:
                in_flight = list(self._in_flight_ids)
            for cid in in_flight:
                self._post_progress(cid)
            self.send_heartbeat("running" if in_flight else "online")
            resp = self._http.get(
                f"{url}/api/relay/pending?limit={max(1, min(25, limit))}",
                headers=self._headers(tok),
                timeout=12.0,
            )
            if resp.status_code >= 300:
                self.last_error = f"http_{resp.status_code}"
                return {"ok": False, "reason": self.last_error, "processed": []}
            data = resp.json() if resp.content else {}
            items: List[Dict[str, Any]] = list(data.get("commands") or [])
            results: List[Dict[str, Any]] = []
            for it in items:
                if sync_exec or is_start_check:
                    results.append(self._process_one(it, is_start_check=is_start_check))
                else:
                    cid = str(it.get("id") or "").strip()
                    with self._in_flight_lock:
                        if cid and cid in self._in_flight_ids:
                            continue
                        if cid:
                            self._in_flight_ids.add(cid)
                    self._worker_pool.submit(self._run_async_job, it, is_start_check)
                    results.append({"cloud_id": cid, "status": "dispatched_async"})
            self.last_sync_at = utc_now_iso()
            self.last_error = ""
            self.last_pulled_count = len(items)
            return {"ok": True, "pulled": len(items), "processed": results, "last_sync_at": self.last_sync_at}
        except Exception as exc:
            self.last_error = str(exc)[:160]
            return {"ok": False, "reason": self.last_error, "processed": []}
        finally:
            self._lock.release()
