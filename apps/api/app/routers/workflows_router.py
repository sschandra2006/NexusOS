from __future__ import annotations

from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.core.dispatcher import dispatch_command_json
from app.core.security import is_true_loopback_request
from app.deps import AppContainer, get_container
from app.workflows.schema import WorkflowPlan

router = APIRouter(prefix="/api/workflows", tags=["workflows"])


class ConfirmWorkflowReq(BaseModel):
    confirm_printer: bool = False


class DryRunEventReq(BaseModel):
    event: Dict[str, Any]


class DispatchCommandReq(BaseModel):
    command: str
    dry_run: bool = False
    channel: str = "local"


@router.post("/dispatch")
def dispatch_command(
    body: DispatchCommandReq,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    # Never trust client-supplied channel="local" on non-loopback / proxied requests
    is_loopback = is_true_loopback_request(request) and not request.headers.get("Authorization")
    channel = body.channel if is_loopback else "remote"
    return dispatch_command_json(container, body.command, dry_run=body.dry_run, channel=channel)


@router.get("")
def list_workflows(container: AppContainer = Depends(get_container)) -> List[Dict[str, Any]]:
    return container.workflows.list_workflows()


@router.post("")
def create_workflow(
    plan: WorkflowPlan,
    request: Request,
    dry_run: bool = False,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Creating workflows requires local Desktop access.")
    return container.workflows.create_workflow(plan, dry_run=dry_run)


@router.post("/{wf_id}/confirm")
def confirm_workflow(
    wf_id: str,
    body: ConfirmWorkflowReq,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Confirming workflows requires local Desktop access.")
    try:
        return container.workflows.confirm_and_start(wf_id, confirm_printer=body.confirm_printer)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{wf_id}/pause")
def pause_workflow(wf_id: str, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    wf = container.workflows.get_workflow(wf_id)
    if not wf:
        raise HTTPException(status_code=404, detail=f"Workflow '{wf_id}' not found.")
    return container.workflows.set_status(wf_id, "paused")


@router.post("/{wf_id}/stop")
def stop_workflow(wf_id: str, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    wf = container.workflows.get_workflow(wf_id)
    if not wf:
        raise HTTPException(status_code=404, detail=f"Workflow '{wf_id}' not found.")
    return container.workflows.set_status(wf_id, "stopped")


@router.post("/{wf_id}/dry-run-event")
def dry_run_event(wf_id: str, body: DryRunEventReq, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.workflows.process_event(wf_id, body.event, dry_run=True)


@router.post("/stop-all")
def stop_all_workflows(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    count = container.workflows.stop_all()
    return {"stopped_count": count}


@router.get("/registry")
def list_delegate_registry(container: AppContainer = Depends(get_container)) -> List[Dict[str, Any]]:
    return container.projects_registry.list_targets()
