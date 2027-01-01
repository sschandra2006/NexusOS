from __future__ import annotations

import json
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session

from app.deps import AppContainer, get_container, get_session
from app.models.schemas import ApprovalDecisionRequest

router = APIRouter(prefix="/api", tags=["approvals-audit"])


@router.get("/approvals")
def list_approvals(
    status: Optional[str] = None,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> List[Dict[str, Any]]:
    items = container.approvals.list_all(session, status=status)
    return [
        {
            "id": it.id,
            "action_type": it.action_type,
            "target_platform": it.target_platform,
            "target_account": it.target_account,
            "account_id": it.account_id,
            "risk_tier": it.risk_tier,
            "summary": it.summary,
            "payload": json.loads(it.payload_json or "{}"),
            "payload_hash": it.payload_hash,
            "source_refs": json.loads(it.source_refs_json or "[]"),
            "status": it.status,
            "result": json.loads(it.result_json or "{}"),
            "expires_at": it.expires_at,
            "created_at": it.created_at,
            "decided_at": it.decided_at,
        }
        for it in items
    ]


@router.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: int,
    payload: ApprovalDecisionRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    client_host = (request.client.host if request.client else "").strip().lower()
    is_loopback = client_host in {"127.0.0.1", "::1", "localhost", "testclient"}
    channel = "local" if is_loopback and not request.headers.get("Authorization") else "remote"
    try:
        updated = container.approvals.decide(
            session=session,
            approval_id=approval_id,
            decision=payload.decision,
            edited_payload=payload.edited_payload,
            channel=channel,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Execution failed: {exc}") from exc

    return {
        "id": updated.id,
        "status": updated.status,
        "risk_tier": updated.risk_tier,
        "result": json.loads(updated.result_json or "{}"),
        "decided_at": updated.decided_at,
    }


@router.get("/audit")
def get_audit_logs(
    limit: int = 50,
    container: AppContainer = Depends(get_container),
) -> List[Dict[str, Any]]:
    return container.vault.read_audit_tail(limit=limit)
