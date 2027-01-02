from __future__ import annotations

import asyncio
import base64
import json
import secrets
from typing import Any, Dict
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.deps import AppContainer, get_container
from app.live.session import LiveCopilotSession, list_live_voices

router = APIRouter(prefix="/api/live", tags=["live-copilot"])


@router.get("/status")
def live_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return {
        "model": container.settings.gemini_live_model,
        "api_version": "v1beta",
        "gemini_configured": bool(container.settings.gemini_api_key),
        "default_voice": container.settings.nexus_live_voice,
        "fps": container.settings.nexus_live_fps,
        "thinking_level": container.settings.nexus_live_thinking_level,
        "overlay": container.overlay.snapshot_state(),
        "overlay_capture_excluded": True,
        "takeover_last_reason": container.takeover.last_reason,
    }


@router.get("/voices")
def get_live_voices(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return list_live_voices(container.settings.gemini_api_key)


@router.post("/stop")
def stop_live(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    container.takeover.stop()
    container.overlay.clear()
    return container.desktop.emergency_stop("live_stop_button")


@router.websocket("/ws")
async def live_websocket(websocket: WebSocket):
    from app.core.security import is_true_loopback_request

    container = get_container()
    token_req = container.settings.nexus_remote_token.strip()
    api_host = container.settings.nexus_api_host.strip().lower()
    is_loopback = is_true_loopback_request(websocket)
    if token_req and not is_loopback:
        supplied = websocket.query_params.get("token", "")
        if not supplied:
            auth = websocket.headers.get("authorization", "")
            supplied = auth.removeprefix("Bearer ").strip()
        if not secrets.compare_digest(supplied, token_req):
            await websocket.close(code=1008, reason="Unauthorized")
            return
    elif not token_req and api_host not in {"127.0.0.1", "::1", "localhost"} and not is_loopback:
        await websocket.close(code=1008, reason="Remote token required")
        return

    await websocket.accept()
    mode = websocket.query_params.get("mode", "guide")
    hwnd = websocket.query_params.get("hwnd", "practice://window")
    voice = websocket.query_params.get("voice", container.settings.nexus_live_voice)
    thinking = websocket.query_params.get("thinking_level", container.settings.nexus_live_thinking_level)

    async def emit(event: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(event))
        except Exception:
            pass

    live = LiveCopilotSession(
        container,
        mode=mode,
        hwnd=hwnd,
        voice=voice,
        thinking_level=thinking,
        emit=emit,
    )
    runner = asyncio.create_task(live.start())

    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            kind = msg.get("type", "")
            if kind == "audio" and msg.get("data"):
                await live.send_audio(base64.b64decode(msg["data"]))
            elif kind == "text" and msg.get("text"):
                await live.send_text(str(msg["text"]))
            elif kind == "audio_end":
                await live.send_audio_end()
            elif kind == "mode" and msg.get("mode"):
                await live.update_mode(str(msg["mode"]))
            elif kind == "stop":
                container.desktop.emergency_stop("ws_stop")
                break
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await live.close()
        if not runner.done():
            runner.cancel()
