from __future__ import annotations

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session

from app.deps import AppContainer, get_container, get_session

router = APIRouter(prefix="/api/desktop", tags=["desktop-artifacts"])


class PreviewRequest(BaseModel):
    hwnd: str = "practice://window"
    crop_rect: Optional[Dict[str, int]] = None
    masks: Optional[List[Dict[str, float]]] = None


class StartRunRequest(BaseModel):
    task: str
    hwnd: str = "practice://window"
    mode: str = "practice"


class StepDecisionRequest(BaseModel):
    decision: str  # approve | reject | cancel


class LiveInputToggleRequest(BaseModel):
    enabled: bool


@router.get("/permissions")
def get_permissions(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.desktop.permissions_status()


@router.get("/models")
def get_models(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.desktop.list_gemini_models()


@router.post("/open-settings")
def open_os_privacy_settings() -> Dict[str, Any]:
    import subprocess
    import sys

    if sys.platform == "win32":
        try:
            subprocess.Popen(["cmd", "/c", "start", "ms-settings:privacy-microphone"])
            return {"opened": True, "target": "ms-settings:privacy-microphone"}
        except Exception as exc:
            return {"opened": False, "error": str(exc)}
    return {"opened": False, "target": "unsupported_os"}


@router.get("/windows")
def get_windows(container: AppContainer = Depends(get_container)) -> List[Dict[str, Any]]:
    return container.desktop.list_windows()


@router.get("/start-menu-apps")
def get_start_menu_apps() -> List[Dict[str, str]]:
    from app.live.local_actions import discover_start_menu_apps

    return [{"name": k, "path": v} for k, v in sorted(discover_start_menu_apps().items())]


@router.post("/live-input")
def toggle_live_input(
    payload: LiveInputToggleRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    from app.core.security import is_true_loopback_request

    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Live input toggle is localhost-only.")
    return container.desktop.set_live_input(payload.enabled)


@router.post("/stop")
def emergency_stop(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.desktop.emergency_stop("ui_stop_button")


@router.post("/preview")
def preview_window(
    payload: PreviewRequest,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    try:
        return container.desktop.preview_window(
            hwnd=payload.hwnd,
            crop_rect=payload.crop_rect,
            masks=payload.masks,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/practice/reset")
def reset_practice(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.desktop.reset_practice()


@router.post("/runs/start")
def start_run(
    payload: StartRunRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    from app.core.security import is_true_loopback_request

    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Desktop runs must be started locally on Desktop.")
    try:
        return container.desktop.start_run(session, payload.task, payload.hwnd, payload.mode)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/runs/{run_id}/next")
def propose_next(
    run_id: int,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    try:
        return container.desktop.propose_next_step(session, run_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/runs/{run_id}/steps/{step_id}/decide")
def decide_step(
    run_id: int,
    step_id: int,
    payload: StepDecisionRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    try:
        return container.desktop.decide_step(session, run_id, step_id, payload.decision)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/artifacts")
def list_artifacts(
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> List[Dict[str, Any]]:
    return container.desktop.list_runs(session)


@router.get("/artifacts/{run_id}/export")
def export_artifact(
    run_id: int,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    try:
        return container.desktop.export_run(session, run_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/artifacts/{run_id}/export-md")
def export_artifact_markdown(
    run_id: int,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    try:
        return {"run_id": run_id, "markdown": container.desktop.export_run_markdown(session, run_id)}
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/artifacts/{run_id}")
def delete_artifact(
    run_id: int,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    container.desktop.delete_run(session, run_id)
    return {"deleted": run_id}


@router.delete("/artifacts")
def clear_artifacts(
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    count = container.desktop.clear_history(session)
    return {"cleared": count}
