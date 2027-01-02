from __future__ import annotations

import time
from typing import Any, Dict
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlmodel import Session, select

from app.deps import AppContainer, get_container, get_session
from app.graph.planner import is_multistep_browser_command
from app.live.local_actions import (
    classify_action_with_ollama,
    execute_safe_local_action,
    parse_safe_local_action,
)
from app.live.local_voice import detect_local_models, transcribe_audio_offline
from app.models.db import ChatMessage
from app.voice.stt import clean_dictation_text, unload_whisper, whisper_status

router = APIRouter(prefix="/api/settings", tags=["settings-models"])


class GeminiKeyRequest(BaseModel):
    api_key: str
    model: str = "gemini-2.5-flash"
    live_model: str = "gemini-4-live"


class LocalVoiceCommandRequest(BaseModel):
    command: str
    mode: str = "guide"
    source: str = "desktop_ui"
    active_hwnd: int | None = None
    active_title: str = ""


def _record_chat(
    session: Session,
    source: str,
    user_cmd: str,
    reply: str,
    provider: str,
    status: str = "completed",
    route: str = "",
    latency_ms: float = 0.0,
) -> None:
    try:
        session.add(
            ChatMessage(
                session_id="desktop",
                source=source,
                role="user",
                content=user_cmd[:2000],
                decision_route=route,
                status=status,
            )
        )
        if (reply or "").strip():
            session.add(
                ChatMessage(
                    session_id="desktop",
                    source=source,
                    role="assistant",
                    content=reply.strip()[:2000],
                    provider=provider,
                    status=status,
                    decision_route=route,
                    latency_ms=round(float(latency_ms), 2),
                )
            )
        session.commit()
    except Exception:
        session.rollback()


@router.get("/models")
def get_models_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    kr_key = container.secrets.keyring.get_secret("gemini_api_key")
    has_gemini = bool(container.settings.gemini_api_key or kr_key)
    local = detect_local_models(container.settings)
    cfg_json = container.vault.read_json("config.json", {})
    strict_cfg_mismatch = bool(cfg_json.get("strict_gemini_desktop")) and not has_gemini and not bool(container.settings.nexus_strict_gemini)
    return {
        "gemini_configured": has_gemini,
        "gemini_model": container.settings.gemini_model,
        "gemini_live_model": container.settings.gemini_live_model,
        "strict_gemini": bool(container.settings.nexus_strict_gemini),
        "strict_gemini_desktop": bool(cfg_json.get("strict_gemini_desktop", False)),
        "gemini_mode_note": (
            "config.json has strict_gemini_desktop=true, but no GEMINI_API_KEY is configured — running local Ollama auto mode."
            if strict_cfg_mismatch
            else ""
        ),
        "keyring": container.secrets.keyring.status(),
        "local": local,
        "decision": container.decision.status(),
        "active_brain": (
            f"gemini ({container.settings.gemini_live_model})"
            if has_gemini
            else (
                f"ollama ({local['active_text_model']}{' + ' + local['active_vision_model'] if local['has_vision_model'] else ''})"
                if local["ollama_online"]
                else "offline_sandbox"
            )
        ),
    }


@router.get("/decision")
def get_decision_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.decision.status()


@router.get("/hardware")
def get_hardware_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Lightweight runtime probe — NEVER triggers Ollama startup or GPU discovery."""
    return {
        "whisper": whisper_status(),
        "ollama": container.llm.ollama_runtime_status(),
        "llamacpp": container.llm.llamacpp_runtime_status() if hasattr(container.llm, "llamacpp_runtime_status") else {"online": False},
        "meshpool": {
            "enabled": bool(getattr(container.settings, "meshpool_enabled", False)),
            "online": container.llm.meshpool_is_online(use_cache=True) if hasattr(container.llm, "meshpool_is_online") else False,
            "url": container.llm._meshpool_v1_url() if hasattr(container.llm, "_meshpool_v1_url") else "",
            "model": str(getattr(container.settings, "meshpool_model", "") or ""),
        },
        "active_provider": container.llm.active_provider(),
        "system1": container.decision.system1.active_engine_name,
        "relay": container.relay.status() if getattr(container, "relay", None) else {"configured": False},
    }


@router.post("/hardware/unload")
def unload_hardware_models(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Free RAM/VRAM immediately without closing the Dashboard."""
    whisper_freed = unload_whisper(only_if_idle_sec=0.0)
    ollama_stopped = container.llm.stop_managed_ollama(only_if_idle_sec=0.0)
    ollama_unload = container.llm.unload_ollama() if not ollama_stopped else {"ok": True, "unloaded": ["stopped_process"]}
    llamacpp_stopped = (
        container.llm.stop_managed_llamacpp(only_if_idle_sec=0.0)
        if hasattr(container.llm, "stop_managed_llamacpp")
        else False
    )
    container.vault.append_audit(
        "hardware_models_unloaded",
        {
            "whisper_freed": whisper_freed,
            "ollama_stopped": ollama_stopped,
            "llamacpp_stopped": llamacpp_stopped,
        },
    )
    return {
        "ok": True,
        "whisper_freed": whisper_freed,
        "ollama_stopped": ollama_stopped,
        "ollama_unload": ollama_unload,
        "llamacpp_stopped": llamacpp_stopped,
    }


@router.get("/history/chat")
def list_chat_history(limit: int = 80, session: Session = Depends(get_session)):
    rows = list(
        session.exec(
            select(ChatMessage).order_by(ChatMessage.id.desc())
        ).all()
    )[: max(1, min(300, limit))]
    return [
        {
            "id": r.id,
            "session_id": r.session_id,
            "source": r.source,
            "role": r.role,
            "content": r.content,
            "provider": r.provider,
            "status": r.status,
            "decision_route": r.decision_route,
            "latency_ms": r.latency_ms,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.delete("/history/chat")
def clear_chat_history(session: Session = Depends(get_session)) -> Dict[str, Any]:
    rows = list(session.exec(select(ChatMessage)).all())
    for r in rows:
        session.delete(r)
    session.commit()
    return {"cleared": len(rows)}


@router.delete("/history/chat/{msg_id}")
def delete_chat_message(msg_id: int, session: Session = Depends(get_session)) -> Dict[str, Any]:
    row = session.get(ChatMessage, msg_id)
    if not row:
        raise HTTPException(status_code=404, detail="Message not found.")
    session.delete(row)
    session.commit()
    return {"deleted": msg_id}


@router.post("/gemini-key")
def save_gemini_key(
    payload: GeminiKeyRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    from app.core.security import is_true_loopback_request

    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="API keys can only be modified locally on Desktop.")
    key = payload.api_key.strip()
    if len(key) < 12:
        raise HTTPException(status_code=400, detail="Enter a valid Google AI Studio Gemini API key.")
    backend = container.secrets.keyring.set_secret("gemini_api_key", key)
    # Apply in-memory for the active session (never logged or returned)
    container.settings.gemini_api_key = key
    container.settings.gemini_model = payload.model.strip() or container.settings.gemini_model
    container.settings.gemini_live_model = payload.live_model.strip() or container.settings.gemini_live_model
    container.vault.append_audit("gemini_key_saved", {"backend": backend, "configured": True})
    return {"saved": True, "backend": backend, "gemini_configured": True}


@router.delete("/gemini-key")
def delete_gemini_key(request: Request, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    from app.core.security import is_true_loopback_request

    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="API keys can only be deleted locally on Desktop.")
    container.secrets.keyring.delete_secret("gemini_api_key")
    container.settings.gemini_api_key = ""
    container.vault.append_audit("gemini_key_deleted", {"configured": False})
    return {"deleted": True, "gemini_configured": False}


@router.post("/transcribe")
async def transcribe_voice(
    file: UploadFile = File(...),
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    """Alias forwarding to the canonical /api/voice/transcribe handler."""
    from app.routers.voice_graph_router import voice_transcribe

    return await voice_transcribe(file=file, container=container)


def _load_system2_context(container: AppContainer, cmd: str):
    profile = container.vault.read_json("profile/profile.json", {})
    skills = container.vault.read_json("profile/skills.json", [])
    similar_cached = container.task_cache.lookup_similar(cmd, top_k=2)
    cache_ref = similar_cached[0] if similar_cached else None
    context_spans = [
        {
            "label": "profile",
            "text": f"Owner: {profile.get('full_name') or 'Owner'}. Summary: {str(profile.get('summary') or '')[:300]}",
            "priority": 0.4,
        },
        {
            "label": "skills",
            "text": "Skills: " + ", ".join(str(s.get("name", "")) for s in skills[:15] if s.get("name")),
            "priority": 0.1,
        },
    ]
    for idx, c_item in enumerate(similar_cached):
        context_spans.append(
            {
                "label": f"past_task_{idx + 1}",
                "text": f"Past succeeded task: '{c_item.get('command')}' via {c_item.get('provider')} -> {c_item.get('reply', '')[:160]}",
                "priority": 0.5,
            }
        )
    return context_spans, cache_ref


@router.post("/local-command")
def run_local_command(
    payload: LocalVoiceCommandRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    """Handle a spoken or typed command via the unified CommandOrchestrator."""
    from app.core.security import is_true_loopback_request

    cmd = clean_dictation_text(payload.command)
    if not cmd:
        raise HTTPException(status_code=400, detail="Command text is required.")
    is_local = is_true_loopback_request(request) and not request.headers.get("Authorization")
    src = (payload.source or "desktop_ui").strip()[:40] if is_local else "mobile"
    res = container.orchestrator.handle(
        cmd,
        source=src,
        mode=payload.mode,
        active_hwnd=payload.active_hwnd if is_local else None,
        active_title=payload.active_title if is_local else "",
        allow_gui_actions=is_local,
    )
    _record_chat(
        session,
        src,
        res.get("command") or cmd,
        str(res.get("reply") or ""),
        str(res.get("provider") or ""),
        str(res.get("status") or "completed"),
        str(res.get("route") or ""),
        float(res.get("latency_ms") or 0.0),
    )
    out: Dict[str, Any] = {
        "reply": res["reply"],
        "provider": res["provider"],
        "decision_trace": res.get("decision_trace", {}),
    }
    for key in ("action_result", "graph_run", "cache_ref"):
        if key in res:
            out[key] = res[key]
    return out


@router.get("/setup/status")
def setup_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Portable first-run hardware profile & local model readiness check."""
    from app.core.first_run import get_setup_status

    return get_setup_status(container.settings, container.vault.root)


@router.post("/setup/download-model")
def setup_download_model(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Download the configured HTTPS GGUF model into <data_dir>/models/ and register with Ollama."""
    from app.core.first_run import download_and_register_model

    url = (container.settings.nexus_model_download_url or "").strip()
    if not url:
        raise HTTPException(
            status_code=400,
            detail="NEXUS_MODEL_DOWNLOAD_URL is not configured yet. Set it to your Hugging Face GGUF URL in settings/.env.",
        )
    res = download_and_register_model(
        download_url=url,
        dest_dir=container.vault.root / "models",
        expected_sha256=(container.settings.nexus_model_sha256 or "").strip(),
        ollama_tag=(container.settings.nexus_action_model or "nexus-action:latest").strip(),
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=str(res.get("error") or "Model download failed."))
    return res
