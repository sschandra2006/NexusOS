from __future__ import annotations

import json
from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.deps import AppContainer, get_container, get_session
from app.models.db import ConnectedAccount, utc_now_iso
from app.models.schemas import ConnectAccountRequest, GitHubReadmePolishRequest

router = APIRouter(prefix="/api", tags=["accounts-github"])


def _sync_account_row(
    session: Session,
    platform: str,
    health: Dict[str, Any],
    capabilities: Dict[str, bool],
) -> ConnectedAccount:
    row = session.exec(select(ConnectedAccount).where(ConnectedAccount.platform == platform)).first()
    if not row:
        row = ConnectedAccount(platform=platform)
    row.account_label = health.get("account_label", "")
    row.status = health.get("status", "disconnected")
    row.scopes_json = json.dumps(health.get("scopes", []))
    row.capabilities_json = json.dumps(capabilities)
    row.last_error = health.get("error")
    if row.status == "connected":
        row.last_sync_at = utc_now_iso()
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


@router.get("/accounts")
def list_accounts(
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for platform, connector in container.connectors.all().items():
        health = connector.health_check()
        caps = connector.get_capabilities()
        row = _sync_account_row(session, platform, health, caps)
        out.append(
            {
                "platform": platform,
                "account_label": row.account_label,
                "status": row.status,
                "scopes": json.loads(row.scopes_json),
                "capabilities": caps,
                "last_sync_at": row.last_sync_at,
                "last_error": row.last_error,
            }
        )
    return out


@router.post("/accounts/{platform}/connect")
def connect_account(
    platform: str,
    payload: ConnectAccountRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    try:
        connector = container.connectors.get(platform)
        res = connector.connect(
            payload.account_label,
            {
                "access_token": payload.access_token,
                "refresh_token": payload.refresh_token,
                "extra": payload.extra,
            },
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    row = _sync_account_row(session, platform.lower(), res, connector.get_capabilities())
    container.vault.append_audit(
        "account_connected",
        {"platform": platform, "status": row.status, "account_label": row.account_label},
    )
    return {
        "platform": row.platform,
        "status": row.status,
        "account_label": row.account_label,
        "scopes": json.loads(row.scopes_json),
    }


@router.post("/accounts/{platform}/disconnect")
def disconnect_account(
    platform: str,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    try:
        connector = container.connectors.get(platform)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    res = connector.disconnect()
    row = _sync_account_row(session, platform.lower(), res, connector.get_capabilities())
    container.vault.append_audit("account_disconnected", {"platform": platform})
    return {"platform": row.platform, "status": row.status}


@router.get("/github/repos")
def list_github_repos(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    try:
        return container.connectors.get("github").read("repos")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/github/readme")
def get_github_readme(
    repo_full_name: str,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    try:
        return container.connectors.get("github").read("readme", repo_full_name=repo_full_name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/github/polish-readme")
def polish_github_readme(
    payload: GitHubReadmePolishRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    gh = container.connectors.get("github")
    try:
        readme_data = gh.read("readme", repo_full_name=payload.repo_full_name)
        repos_data = gh.read("repos")
        repo_meta = next(
            (r for r in repos_data.get("items", []) if r.get("full_name") == payload.repo_full_name),
            {},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    proposal = container.share_composer.polish_github_readme(
        repo_full_name=payload.repo_full_name,
        current_readme=readme_data.get("content", ""),
        repo_meta=repo_meta,
        goal=payload.goal,
    )
    approval = container.approvals.enqueue(
        session=session,
        action_type="update_github_readme",
        target_platform="github",
        target_account=payload.repo_full_name,
        summary=f"Update README.md for {payload.repo_full_name}",
        payload={
            "repo_full_name": payload.repo_full_name,
            "content": proposal["proposed_readme"],
            "commit_message": "docs: polish README.md via NexusOS",
        },
        source_refs=[f"github:{payload.repo_full_name}"],
    )
    return {
        "proposed_readme": proposal["proposed_readme"],
        "provider": proposal["provider"],
        "approval_id": approval.id,
    }
