from __future__ import annotations

"""
Thin Command-Only API for NEXUS Mobile (App 2).

NEXUS Mobile runs ZERO AI models and stores ZERO secrets on the phone.
Every command executes locally on NEXUS Desktop through:
Attention Context Pruner -> Laya System 1 -> Policy Gate -> System 2 (qwen2.5:3b).
"""

import socket
from typing import Any, Dict, List
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session, select

from app.deps import AppContainer, get_container, get_session
from app.live.local_voice import detect_local_models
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


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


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
    return {
        "lan_ip": ip,
        "mobile_url_lan": f"http://{ip}:{port}/mobile",
        "mobile_url_local": f"http://127.0.0.1:{port}/mobile",
        "auth_required": bool(container.settings.nexus_remote_token.strip()),
        "mic_note": "Mobile browsers allow mic capture on localhost or HTTPS (use mkcert or Tailscale HTTPS for LAN voice).",
        "mode": "100% local — Desktop acts as master switch",
    }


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
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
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

    res = container.orchestrator.handle(cmd, source="mobile", allow_gui_actions=True)
    reply = str(res.get("reply") or "")
    provider = str(res.get("provider") or "")
    status = str(res.get("status") or "completed")
    route = str(res.get("route") or "")
    latency_ms = float(res.get("latency_ms") or 0.0)
    trace = res.get("decision_trace") or {}

    row.status = status
    row.result_summary = reply[:1500]
    row.finished_at = utc_now_iso()
    session.add(row)
    session.add(ChatMessage(session_id="mobile_lan", source="mobile_lan", role="user", content=cmd[:2000], decision_route=route, status=status, remote_command_id=row.id))
    if reply.strip():
        session.add(ChatMessage(session_id="mobile_lan", source="mobile_lan", role="assistant", content=reply.strip()[:2000], provider=provider, status=status, decision_route=route, latency_ms=latency_ms, remote_command_id=row.id))
    session.commit()
    container.vault.append_audit(
        "mobile_command_processed",
        {"id": row.id, "provider": provider, "status": status, "system1_route": trace.get("system1_route", route)},
    )
    return {
        "id": row.id,
        "status": status,
        "reply": reply,
        "provider": provider,
        "decision_trace": trace,
    }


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
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "localhost"}:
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

    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "localhost"}:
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
