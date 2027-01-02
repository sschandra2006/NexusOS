from __future__ import annotations

"""
Thin Command-Only API for NEXUS Mobile (App 2).

NEXUS Mobile runs ZERO AI models and stores ZERO secrets on the phone.
Every command executes locally on NEXUS Desktop through:
Attention Context Pruner -> Laya System 1 -> Policy Gate -> System 2 (qwen2.5:3b).
"""

import ipaddress
import json
import mimetypes
import socket
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app.core.security import is_true_loopback_request
from app.deps import AppContainer, get_container, get_session
from app.live.local_voice import detect_local_models
from app.mobile.crypto_e2ee import generate_e2ee_key
from app.mobile.discovery import detect_lan_ip
from app.mobile.relay_sync import validate_shareable_file
from app.models.db import ApprovalItem, ChatMessage, RemoteCommand, utc_now_iso
from app.voice.stt import clean_dictation_text, unload_whisper

router = APIRouter(prefix="/api/mobile", tags=["nexus-mobile"])


class RelayConfigRequest(BaseModel):
    relay_url: str
    relay_token: str = ""
    poll_sec: int = 20


class MobileCommandRequest(BaseModel):
    command: str
    device_name: str = "NEXUS Mobile"


class MobileSearchRequest(BaseModel):
    query: str
    category: Optional[str] = None
    limit: int = 6
    fetch_url: Optional[str] = None


class MobileShareFileRequest(BaseModel):
    file_path: str
    ttl_sec: int = 3600


class PairExchangeRequest(BaseModel):
    code: str


def _validate_public_https_url(raw_url: str) -> str:
    """Strictly allow public https:// URLs only (blocks SSRF / private / loopback IPs)."""
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(status_code=400, detail="fetch_url must be a valid public https:// URL.")
    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain", "metadata.google.internal"}:
        raise HTTPException(status_code=400, detail="Blocked private/internal host.")
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Unable to resolve host: {host}") from exc
    if not infos:
        raise HTTPException(status_code=400, detail=f"Host resolved to no addresses: {host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise HTTPException(status_code=400, detail=f"Blocked non-public IP for host: {host}")
    return url


def _detect_lan_ip() -> str:
    return detect_lan_ip()


@router.get("/status")
def mobile_status(
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    local = detect_local_models(container.settings)
    pending = list(session.exec(select(ApprovalItem).where(ApprovalItem.status == "pending")).all())
    return {
        "desktop_online": True,
        "vault_frozen": container.secrets.is_frozen(),
        "active_model": container.settings.ollama_model if local["ollama_online"] else "offline",
        "ollama_online": local["ollama_online"],
        "desktop_active_run_id": container.desktop.active_run_id,
        "policy_engine": container.desktop.permissions_status()["policy_engine"],
        "decision_engine": container.decision.status(),
        "pending_approvals": [
            {
                "id": a.id,
                "action_type": a.action_type,
                "summary": a.summary,
                "risk_tier": a.risk_tier,
                "remote_allowed": a.risk_tier != "critical",
                "created_at": a.created_at,
            }
            for a in pending
        ],
    }


@router.get("/pair-info")
def mobile_pair_info(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    ip = _detect_lan_ip()
    port = container.settings.nexus_api_port
    lan_url = f"http://{ip}:{port}"
    relay_url = (container.settings.nexus_relay_url or "").strip().rstrip("/")
    auth_req = bool(container.settings.nexus_remote_token.strip())
    has_e2ee = bool((container.secrets.keyring.get_secret("nexus_relay_e2ee_key") or "").strip())
    return {
        "lan_ip": ip,
        "lan_url": lan_url,
        "mobile_url_lan": f"{lan_url}/mobile",
        "mobile_url_local": f"http://127.0.0.1:{port}/mobile",
        "relay_url": relay_url,
        "device_fingerprint": container.device_fingerprint,
        "mdns": container.discovery.status(),
        "auth_required": auth_req,
        "e2ee_configured": has_e2ee,
        "pairing_code_active": container.pairing_codes.has_active_code(),
        "qr_payload": {
            "v": 1,
            "lan_url": lan_url,
            "relay_url": relay_url,
            "fingerprint": container.device_fingerprint,
            "auth_required": auth_req,
        },
        "mic_note": "Mobile browsers allow mic capture on localhost or HTTPS (use Tailscale HTTPS or Cloudflare Relay for voice).",
        "mode": "100% local — Desktop acts as master switch",
    }


@router.post("/pair/code")
def mobile_issue_pair_code(request: Request, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Localhost-only: issue a single-use 6-digit pairing code (valid 5 min, max 5 guesses)."""
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Pairing codes can only be generated locally on Desktop.")
    return {
        **container.pairing_codes.issue(),
        "device_fingerprint": container.device_fingerprint,
    }


@router.post("/pair/exchange")
def mobile_exchange_pair_code(
    payload: PairExchangeRequest,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    """Exchange a valid 1-time 6-digit code for the remote token + optional E2EE key."""
    if not container.pairing_codes.exchange(payload.code):
        raise HTTPException(status_code=401, detail="Invalid, expired, or locked pairing code.")
    ip = _detect_lan_ip()
    port = container.settings.nexus_api_port
    return {
        "ok": True,
        "lan_url": f"http://{ip}:{port}",
        "relay_url": (container.settings.nexus_relay_url or "").strip().rstrip("/"),
        "device_fingerprint": container.device_fingerprint,
        "remote_token": container.settings.nexus_remote_token.strip(),
        "e2ee_key": (container.secrets.keyring.get_secret("nexus_relay_e2ee_key") or "").strip(),
    }


@router.post("/relay/e2ee/rotate")
def mobile_rotate_e2ee_key(request: Request, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Localhost-only: rotate the AES-256-GCM E2EE key stored strictly in SecretVault."""
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Localhost only.")
    new_key = generate_e2ee_key()
    container.secrets.keyring.set_secret("nexus_relay_e2ee_key", new_key)
    container.vault.append_audit("relay_e2ee_key_rotated", {"bytes": 32})
    return {"ok": True, "e2ee_configured": True}


@router.get("/history")
def mobile_history(session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    rows = list(
        session.exec(
            select(RemoteCommand)
            .where(RemoteCommand.source.in_(["nexus_mobile", "mobile_queue"]))  # type: ignore[attr-defined]
            .order_by(RemoteCommand.id.desc())
        ).all()
    )[:30]
    return [
        {
            "id": r.id,
            "source": r.source,
            "cloud_id": r.cloud_id,
            "command_text": r.command_text,
            "status": r.status,
            "result_summary": r.result_summary,
            "created_at": r.created_at,
            "finished_at": r.finished_at,
        }
        for r in rows
    ]


@router.get("/relay/status")
def relay_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.relay.status()


@router.post("/relay/config")
def relay_config(
    payload: RelayConfigRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Relay configuration is localhost-only.")
    url = payload.relay_url.strip().rstrip("/")
    if url:
        parsed = urlparse(url)
        is_local = (parsed.hostname or "").lower() in {"127.0.0.1", "localhost", "::1"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and is_local):
            raise HTTPException(
                status_code=400,
                detail="Relay URL must use https:// (plain http:// is only allowed for localhost testing).",
            )
    poll_sec = max(10, min(300, int(payload.poll_sec or 20)))
    container.settings.nexus_relay_url = url
    container.settings.nexus_relay_poll_sec = poll_sec
    cfg = container.vault.read_json("config.json", {})
    if not isinstance(cfg, dict):
        cfg = {}
    cfg["nexus_relay_url"] = url
    cfg["nexus_relay_poll_sec"] = poll_sec
    container.vault.write_json("config.json", cfg)
    if payload.relay_token.strip():
        container.secrets.keyring.set_secret("nexus_relay_token", payload.relay_token.strip())
        container.settings.nexus_relay_token = payload.relay_token.strip()
    container.vault.append_audit("relay_config_updated", {"configured": bool(url), "has_token": bool(payload.relay_token.strip())})
    return container.relay.status()


@router.post("/relay/sync")
def relay_sync_now(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.relay.run_sync(is_start_check=False)


@router.get("/corpus/stats")
def mobile_corpus_stats(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Return offline SQLite FTS5 corpus stats (zero MCP)."""
    return {
        "mode": "local_sqlite_fts5_zero_mcp",
        **container.cyber_corpus.stats(),
        "fetcher_status": container.blood_browser.status(),
    }


def _run_mobile_search(
    container: AppContainer,
    query: str,
    *,
    category: Optional[str] = None,
    limit: int = 6,
    fetch_url: Optional[str] = None,
) -> Dict[str, Any]:
    results = container.cyber_corpus.search(query, category=category, limit=limit)
    out: Dict[str, Any] = {
        "ok": True,
        "mode": "local_sqlite_fts5_zero_mcp",
        "query": query,
        "category": category or "",
        "count": len(results),
        "results": results,
    }
    if fetch_url:
        safe_url = _validate_public_https_url(fetch_url)
        fetched = container.blood_browser.fetch_public(safe_url, max_chars=2400)
        if fetched.get("ok"):
            text = str(fetched.get("text") or "")
            out["web_fetch"] = {
                "ok": True,
                "engine": fetched.get("engine", "blood_browser"),
                "url": safe_url,
                "untrusted_content": f"<untrusted_data source=\"{safe_url}\">\n{text}\n</untrusted_data>",
            }
        else:
            out["web_fetch"] = {
                "ok": False,
                "engine": fetched.get("engine", ""),
                "error": str(fetched.get("error") or "fetch_failed"),
            }
    return out


@router.get("/search")
def mobile_search_get(
    q: str = Query(default="", max_length=300),
    category: Optional[str] = Query(default=None, max_length=40),
    limit: int = Query(default=6, ge=1, le=20),
    fetch_url: Optional[str] = Query(default=None, max_length=500),
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    return _run_mobile_search(container, q, category=category, limit=limit, fetch_url=fetch_url)


@router.post("/search")
def mobile_search_post(
    payload: MobileSearchRequest,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    return _run_mobile_search(
        container,
        payload.query,
        category=payload.category,
        limit=payload.limit,
        fetch_url=payload.fetch_url,
    )


@router.post("/relay/share-file")
def mobile_relay_share_file(
    payload: MobileShareFileRequest,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    """Validate and upload a safe file (<= 25 MB, inside allowlisted share roots) to Relay R2 (1-hr TTL)."""
    from app.mobile.file_finder import _is_within_root, default_share_roots

    ok, reason, resolved = validate_shareable_file(
        Path(payload.file_path),
        vault_root=container.vault.root,
    )
    if not ok or resolved is None:
        raise HTTPException(status_code=400, detail=reason)
    roots = default_share_roots(
        container.vault.root,
        extra_roots=str(getattr(container.settings, "nexus_mobile_share_roots", "") or ""),
    )
    if not any(_is_within_root(resolved, r.resolve()) for r in roots):
        raise HTTPException(status_code=403, detail="File must reside inside an allowlisted share folder.")
    res = container.relay.upload_relay_file(resolved, ttl_sec=payload.ttl_sec)
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=str(res.get("error") or "relay_upload_failed"))
    container.vault.append_audit("relay_file_shared", {"name": resolved.name, "bytes": resolved.stat().st_size, "file_id": res.get("file_id", "")})
    return res


@router.post("/command")
def mobile_command(
    payload: MobileCommandRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    cmd = clean_dictation_text(payload.command)
    if not cmd:
        raise HTTPException(status_code=400, detail="Command text is required.")

    row = RemoteCommand(
        source="nexus_mobile",
        command_text=cmd,
        target_project=payload.device_name[:80],
        status="running",
    )
    session.add(row)
    session.commit()
    session.refresh(row)

    res = container.orchestrator.handle(cmd, source="mobile", allow_gui_actions=False)
    reply = str(res.get("reply") or "")
    provider = str(res.get("provider") or "")
    status = str(res.get("status") or "completed")
    route = str(res.get("route") or "")
    latency_ms = float(res.get("latency_ms") or 0.0)
    trace = res.get("decision_trace") or {}
    attachment = res.get("attachment")

    row.status = status
    row.result_summary = reply[:3000]
    row.attachment_meta_json = json.dumps(attachment) if isinstance(attachment, dict) else ""
    row.finished_at = utc_now_iso()
    session.add(row)
    session.add(ChatMessage(session_id="mobile_lan", source="mobile_lan", role="user", content=cmd[:2000], decision_route=route, status=status, remote_command_id=row.id))
    if reply.strip():
        session.add(ChatMessage(session_id="mobile_lan", source="mobile_lan", role="assistant", content=reply.strip()[:2000], provider=provider, status=status, decision_route=route, latency_ms=latency_ms, remote_command_id=row.id))
    session.commit()
    container.vault.append_audit(
        "mobile_command_processed",
        {"id": row.id, "provider": provider, "status": status, "system1_route": trace.get("system1_route", route), "has_attachment": bool(attachment)},
    )
    return {
        "id": row.id,
        "status": status,
        "reply": reply,
        "provider": provider,
        "decision_trace": trace,
        "attachment": attachment,
    }


@router.get("/files/{download_token}")
def mobile_download_direct_file(
    download_token: str,
    container: AppContainer = Depends(get_container),
):
    """Consume a single-use 10-min direct HTTPS download token issued by file_finder."""
    entry = container.file_transfers.consume_direct_token(download_token)
    if entry is None:
        raise HTTPException(status_code=404, detail="Download link expired or already used.")
    file_path, filename = entry
    ok, reason, resolved = validate_shareable_file(file_path, vault_root=container.vault.root)
    if not ok or resolved is None:
        raise HTTPException(status_code=403, detail=reason)
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return FileResponse(str(resolved), media_type=mime, filename=filename)


@router.post("/stop")
def mobile_emergency_stop(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    res = container.desktop.emergency_stop("mobile_remote_stop")
    container.vault.append_audit("mobile_emergency_stop", {"result": res})
    return {"stopped": True, "detail": res}


@router.post("/approvals/{approval_id}/{decision}")
def mobile_decide_approval(
    approval_id: int,
    decision: str,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    if decision not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="Decision must be approve or reject.")
    item = session.get(ApprovalItem, approval_id)
    if not item:
        raise HTTPException(status_code=404, detail="Approval not found.")
    if decision == "approve" and item.risk_tier == "critical":
        raise HTTPException(
            status_code=403,
            detail="Critical actions (passwords, payments, deletions) must be approved physically on Desktop.",
        )
    try:
        updated = container.approvals.decide(session, approval_id, decision, channel="remote")
        return {
            "id": updated.id,
            "status": updated.status,
            "risk_tier": updated.risk_tier,
            "decided_at": updated.decided_at,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/internal/unload-model")
def internal_unload_model(request: Request, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Localhost-only shutdown hook called by nexus_app.pyw to flush VRAM/RAM on quit."""
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Localhost only.")
    container.desktop.emergency_stop("desktop_app_shutdown")
    unload_whisper(only_if_idle_sec=0.0)
    try:
        from app.voice.stt_onnx import unload_onnx_stt

        unload_onnx_stt(only_if_idle_sec=0.0)
    except Exception:
        pass
    ollama_stopped = container.llm.stop_managed_ollama(only_if_idle_sec=0.0)
    if hasattr(container.llm, "stop_managed_llamacpp"):
        container.llm.stop_managed_llamacpp(only_if_idle_sec=0.0)
    res = container.llm.unload_ollama() if not ollama_stopped else {"ok": True, "unloaded": ["stopped_process"]}
    return {"ok": True, "ollama_stopped": ollama_stopped, **res}


@router.post("/internal/shutdown")
def internal_shutdown(request: Request, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Localhost-only full shutdown hook triggered by the Floating Mic [Close] button."""
    import ctypes
    import sys

    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Localhost only.")
    container.desktop.emergency_stop("floating_mic_close")
    unload_whisper(only_if_idle_sec=0.0)
    try:
        from app.voice.stt_onnx import unload_onnx_stt

        unload_onnx_stt(only_if_idle_sec=0.0)
    except Exception:
        pass
    container.llm.stop_managed_ollama(only_if_idle_sec=0.0)
    if hasattr(container.llm, "stop_managed_llamacpp"):
        container.llm.stop_managed_llamacpp(only_if_idle_sec=0.0)
    signaled = False
    if sys.platform == "win32":
        EVENT_MODIFY_STATE = 0x0002
        h = ctypes.windll.kernel32.OpenEventW(EVENT_MODIFY_STATE, False, "Local\\NEXUS_Desktop_Quit")
        if h:
            signaled = bool(ctypes.windll.kernel32.SetEvent(h))
            ctypes.windll.kernel32.CloseHandle(h)
    return {"ok": True, "signaled_launcher": signaled}
