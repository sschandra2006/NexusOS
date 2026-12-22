from __future__ import annotations

from typing import Any, Dict
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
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
    return {
        "gemini_configured": has_gemini,
        "gemini_model": container.settings.gemini_model,
        "gemini_live_model": container.settings.gemini_live_model,
        "strict_gemini": bool(container.settings.nexus_strict_gemini),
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
        "system1": container.decision.system1.active_engine_name,
        "relay": container.relay.status() if getattr(container, "relay", None) else {"configured": False},
    }


@router.post("/hardware/unload")
def unload_hardware_models(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    """Free RAM/VRAM immediately without closing the Dashboard."""
    whisper_freed = unload_whisper(only_if_idle_sec=0.0)
    ollama_stopped = container.llm.stop_managed_ollama(only_if_idle_sec=0.0)
    ollama_unload = container.llm.unload_ollama() if not ollama_stopped else {"ok": True, "unloaded": ["stopped_process"]}
    container.vault.append_audit(
        "hardware_models_unloaded",
        {"whisper_freed": whisper_freed, "ollama_stopped": ollama_stopped},
    )
    return {
        "ok": True,
        "whisper_freed": whisper_freed,
        "ollama_stopped": ollama_stopped,
        "ollama_unload": ollama_unload,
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
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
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
def delete_gemini_key(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    container.secrets.keyring.delete_secret("gemini_api_key")
    container.settings.gemini_api_key = ""
    container.vault.append_audit("gemini_key_deleted", {"configured": False})
    return {"deleted": True, "gemini_configured": False}


@router.post("/transcribe")
async def transcribe_voice(file: UploadFile = File(...)) -> Dict[str, Any]:
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty audio upload.")
    suffix = ".webm"
    if file.filename and "." in file.filename:
        suffix = "." + file.filename.rsplit(".", 1)[-1].lower()
    return transcribe_audio_offline(data, suffix=suffix)


@router.post("/local-command")
def run_local_command(
    payload: LocalVoiceCommandRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    """Handle a spoken or typed command through Wispr cleanup -> Attention + Laya S1 -> Step-Graph / Local Action / Fast JSON Classifier / System 2."""
    cmd = clean_dictation_text(payload.command)
    if not cmd:
        raise HTTPException(status_code=400, detail="Command text is required.")
    src = (payload.source or "desktop_ui").strip()[:40]

    # Build compact context spans pruned by Attention for the 4 GB VRAM budget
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

    # 1. Safety floor + Dual-Process Decision Harness (Laya S1 + Attention budget)
    action = parse_safe_local_action(cmd)
    multistep_browser = is_multistep_browser_command(cmd)
    harness_res = container.decision.route_command(
        command=cmd,
        context_spans=context_spans,
        has_deterministic_action=(action is not None and action.get("kind") != "blocked") or multistep_browser,
        source="desktop",
    )

    if harness_res.final_route == "unsafe_block" or (action and action.get("kind") == "blocked"):
        msg = (action or {}).get("reason") or harness_res.decision.reason
        reply = f"Blocked by NEXUS safety policy: {msg}"
        container.vault.append_audit("local_action_blocked", {"reason": msg[:200], "route": harness_res.final_route})
        _record_chat(session, src, cmd, reply, "policy_gate", "blocked", harness_res.final_route, harness_res.total_latency_ms)
        return {
            "reply": reply,
            "provider": "policy_gate",
            "decision_trace": harness_res.trace,
        }

    # 2. Native in-app actions (agy CLI, pywinauto UIA clicks, safe SendInput typing/hotkeys)
    from app.desktop.app_agent import execute_in_app_command, parse_in_app_command

    in_app = parse_in_app_command(cmd)
    if in_app is not None:
        outcome = execute_in_app_command(
            in_app,
            active_hwnd=payload.active_hwnd,
            active_title=payload.active_title,
        )
        sid = "agy_dispatch" if in_app.get("kind") == "agy_task" else "in_app_control"
        container.skills.record_outcome(
            skill_id=sid,
            command=cmd,
            ok=bool(outcome.get("ok")),
            failure_reason="" if outcome.get("ok") else str(outcome.get("message", "")),
            route="in_app",
        )
        container.vault.append_audit(
            "in_app_action_executed",
            {"kind": in_app.get("kind"), "ok": outcome.get("ok", False)},
        )
        reply = str(outcome.get("message") or ("Done." if outcome.get("ok") else "In-app action failed."))
        prov = str(outcome.get("provider") or "app_agent")
        st = "completed" if outcome.get("ok") else "failed"
        _record_chat(session, src, cmd, reply, prov, st, "in_app", harness_res.total_latency_ms)
        return {
            "reply": reply,
            "provider": prov,
            "action_result": outcome,
            "decision_trace": harness_res.trace,
        }

    # 3. Multi-step browser / media Step-Graph runs BEFORE bare URL opens!
    if multistep_browser:
        graph_res = container.graph.run_command(cmd, dry_run=False, source="desktop")
        if graph_res.get("status") != "unmatched":
            sid = str(graph_res.get("skill_id") or "youtube_play")
            container.skills.record_outcome(
                skill_id=sid,
                command=cmd,
                ok=bool(graph_res.get("ok")),
                failure_reason="" if graph_res.get("ok") else str(graph_res.get("message", "")),
                route="step_graph",
            )
            reply = str(graph_res.get("message") or "Browser workflow finished.")
            if graph_res.get("ok"):
                container.task_cache.record_success(
                    command=cmd,
                    provider="step_graph_playwright",
                    reply=reply,
                    skill_id=sid,
                    final_url=str(graph_res.get("final_url") or ""),
                    steps_summary=[str(s.get("label") or "") for s in (graph_res.get("steps") or [])],
                )
            else:
                container.task_cache.invalidate(cmd, reason=reply)
            _record_chat(session, src, cmd, reply, "step_graph_playwright", "completed" if graph_res.get("ok") else "failed", "step_graph", harness_res.total_latency_ms)
            return {
                "reply": reply,
                "provider": "step_graph_playwright",
                "graph_run": graph_res,
                "cache_ref": cache_ref,
                "decision_trace": harness_res.trace,
            }

    # 4. Single-pass fast structured JSON classifier (1–3s, think=False, supports Start Menu + in-app + clarify!)
    if action is None and harness_res.final_route in {"local_action", "desktop_control"}:
        classified = classify_action_with_ollama(container.llm, cmd, active_title=payload.active_title)
        if classified is not None:
            ckind = classified.get("kind")
            if ckind == "clarify":
                reply = str(classified.get("message") or "Which app or project should I open?")
                _record_chat(session, src, cmd, reply, "ollama_clarify", "completed", harness_res.final_route, harness_res.total_latency_ms)
                return {
                    "reply": reply,
                    "provider": "ollama_clarify",
                    "cache_ref": cache_ref,
                    "decision_trace": harness_res.trace,
                }
            if ckind in {"uia_click", "hotkey"}:
                outcome = execute_in_app_command(
                    classified,
                    active_hwnd=payload.active_hwnd,
                    active_title=payload.active_title,
                )
                reply = str(outcome.get("message") or ("Done." if outcome.get("ok") else "In-app action failed."))
                prov = str(outcome.get("provider") or "app_agent")
                st = "completed" if outcome.get("ok") else "failed"
                container.vault.append_audit("in_app_action_executed", {"kind": ckind, "ok": outcome.get("ok", False)})
                _record_chat(session, src, cmd, reply, prov, st, "in_app", harness_res.total_latency_ms)
                return {
                    "reply": reply,
                    "provider": prov,
                    "action_result": outcome,
                    "cache_ref": cache_ref,
                    "decision_trace": harness_res.trace,
                }
            action = classified

    if action is not None:
        outcome = execute_safe_local_action(action)
        sid = "open_desktop_app" if action.get("kind") in {"open_desktop_app", "open_app"} else "open_website"
        reply = str(outcome.get("message") or outcome.get("error") or "No local action executed.")
        container.skills.record_outcome(
            skill_id=sid,
            command=cmd,
            ok=bool(outcome.get("executed")),
            failure_reason="" if outcome.get("executed") else str(outcome.get("error") or reply),
            route="local_action",
        )
        if outcome.get("executed"):
            container.task_cache.record_success(
                command=cmd,
                provider="local_action",
                reply=reply,
                skill_id=sid,
                final_url=str(outcome.get("url") or ""),
            )
        container.vault.append_audit(
            "local_action_executed",
            {"kind": action.get("kind"), "label": action.get("label", ""), "executed": outcome.get("executed", False)},
        )
        prov = "local_action" if outcome.get("executed") else "policy_gate"
        st = "completed" if outcome.get("executed") else "blocked"
        _record_chat(session, src, cmd, reply, prov, st, "local_action", harness_res.total_latency_ms)
        return {
            "reply": reply,
            "provider": prov,
            "action_result": outcome,
            "cache_ref": cache_ref,
            "decision_trace": harness_res.trace,
        }

    # 5. If routed as desktop_control and still unmatched, inspect controls in active window instead of dead-end message!
    if harness_res.final_route == "desktop_control":
        if payload.active_hwnd:
            inspected = execute_in_app_command(
                {"kind": "uia_inspect"},
                active_hwnd=payload.active_hwnd,
                active_title=payload.active_title,
            )
            if inspected.get("ok") and inspected.get("controls"):
                reply = f"Couldn't match that UI step directly. {inspected.get('message')}"
                _record_chat(session, src, cmd, reply, "pywinauto_uia", "completed", "desktop_control", harness_res.total_latency_ms)
                return {
                    "reply": reply,
                    "provider": "pywinauto_uia",
                    "action_result": inspected,
                    "decision_trace": harness_res.trace,
                }
        reply = "Say the exact control or app name (for example: 'open Notepad', 'click Save button', or 'in Antigravity run tests')."
        _record_chat(session, src, cmd, reply, "desktop_router", "completed", "desktop_control", harness_res.total_latency_ms)
        return {
            "reply": reply,
            "provider": "desktop_router",
            "decision_trace": harness_res.trace,
        }

    # 6. General reasoning / drafting escalated to System 2 (think=False fast mode) with attention-pruned context
    pruned_ctx = harness_res.attention.to_context_text()
    active_ctx = f" Active window: {payload.active_title}." if payload.active_title else ""
    system_prompt = (
        "You are NEXUS, the user's calm, direct local-first personal AI assistant. "
        "No fluff, no AI clichés, no robotic phrasing. Respond in 2–4 concise, practical sentences. "
        f"Mode: {payload.mode}.{active_ctx} {pruned_ctx}"
    ).strip()
    res = container.llm.generate(
        prompt=cmd,
        system_prompt=system_prompt,
        fallback_text=f"Received command: '{cmd}'. Local Ollama ({container.settings.ollama_model}) is currently unreachable or returned no text.",
    )
    reply_text = (res.get("text") or "").strip() or f"No action executed for '{cmd}'."
    if res["provider"] == "ollama" and (res.get("text") or "").strip():
        container.task_cache.record_success(
            command=cmd,
            provider="ollama",
            reply=reply_text,
            skill_id="chat_reply",
        )
    container.vault.append_audit(
        "voice_command_processed",
        {
            "provider": res["provider"],
            "command_len": len(cmd),
            "mode": payload.mode,
            "system1_route": harness_res.decision.route,
            "tokens_saved": harness_res.attention.tokens_saved,
        },
    )
    st = "completed" if res["provider"] not in {"offline", "gemini_error", "gemini_unavailable"} else "failed"
    _record_chat(session, src, cmd, reply_text, res["provider"], st, harness_res.final_route, harness_res.total_latency_ms)
    return {
        "reply": reply_text,
        "provider": res["provider"],
        "cache_ref": cache_ref,
        "decision_trace": harness_res.trace,
    }
