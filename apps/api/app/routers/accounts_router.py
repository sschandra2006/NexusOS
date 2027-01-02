from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, select

from app.connectors.google_suite import (
    GOOGLE_DEFAULT_SCOPES,
    build_google_pkce_auth_url,
    exchange_google_code,
)
from app.deps import AppContainer, get_container, get_session
from app.models.db import ConnectedAccount, utc_now_iso
from app.models.schemas import (
    AccountAutonomyUpdate,
    BrowserAccountCreateRequest,
    CloudflareDnsUpdateRequest,
    ConnectAccountRequest,
    GitHubReadmePolishRequest,
)

router = APIRouter(prefix="/api", tags=["accounts-universal"])

# Ephemeral PKCE state stored in memory only (never logged or committed)
_PKCE_STATES: Dict[str, Dict[str, Any]] = {}


def _safe_slug(raw: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", (raw or "default").lower()).strip("-") or "default"


def _sync_account_row(
    session: Session,
    platform: str,
    health: Dict[str, Any],
    capabilities: Dict[str, bool],
    account_id: str = "",
    auth_tier: str = "",
    autonomy_level: Optional[int] = None,
    site_url: str = "",
    browser_profile_dir: str = "",
) -> ConnectedAccount:
    aid = account_id or platform
    row = session.exec(select(ConnectedAccount).where(ConnectedAccount.account_id == aid)).first()
    if not row:
        row = session.exec(
            select(ConnectedAccount).where(
                ConnectedAccount.platform == platform,
                ConnectedAccount.account_id == "",
            )
        ).first()
    if not row:
        row = ConnectedAccount(account_id=aid, platform=platform)
    row.account_id = aid
    row.account_label = health.get("account_label", row.account_label or "")
    row.status = "frozen" if row.is_frozen else health.get("status", "disconnected")
    row.scopes_json = json.dumps(health.get("scopes", []))
    row.capabilities_json = json.dumps(capabilities)
    row.last_error = health.get("error")
    if auth_tier or health.get("auth_tier"):
        row.auth_tier = auth_tier or health.get("auth_tier", row.auth_tier)
    if autonomy_level is not None:
        row.autonomy_level = autonomy_level
    if site_url:
        row.site_url = site_url
    if browser_profile_dir:
        row.browser_profile_dir = browser_profile_dir
    if health.get("expires_at"):
        row.token_expires_at = health["expires_at"]
    if row.status == "connected":
        row.last_sync_at = utc_now_iso()
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _serialize_account(row: ConnectedAccount, container: AppContainer) -> Dict[str, Any]:
    cred_key = row.account_id or row.platform
    return {
        "id": row.id,
        "account_id": row.account_id or row.platform,
        "platform": row.platform,
        "account_label": row.account_label,
        "auth_tier": row.auth_tier,
        "autonomy_level": row.autonomy_level,
        "status": "frozen" if row.is_frozen else row.status,
        "is_frozen": row.is_frozen,
        "scopes": json.loads(row.scopes_json or "[]"),
        "capabilities": json.loads(row.capabilities_json or "{}"),
        "site_url": row.site_url,
        "browser_profile_dir": row.browser_profile_dir,
        "token_expires_at": row.token_expires_at,
        "last_sync_at": row.last_sync_at,
        "last_error": row.last_error,
        "credentials_meta": container.secrets.get_credentials_meta(cred_key),
    }


@router.get("/accounts")
def list_accounts(
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> List[Dict[str, Any]]:
    # Ensure every default platform has at least one row
    for platform, connector in container.connectors.all().items():
        if platform == "browser":
            continue
        existing = session.exec(
            select(ConnectedAccount).where(ConnectedAccount.platform == platform)
        ).first()
        if not existing:
            health = connector.health_check()
            default_tier = "oauth" if platform in {"gmail", "calendar", "drive", "linkedin", "x", "instagram"} else "scoped_token"
            _sync_account_row(session, platform, health, connector.get_capabilities(), account_id=platform, auth_tier=default_tier)
        else:
            # Refresh health if not multi-account custom
            try:
                health = connector.health_check()
                if existing.account_id in {"", platform}:
                    _sync_account_row(session, platform, health, connector.get_capabilities(), account_id=existing.account_id or platform)
            except TypeError:
                pass

    rows = list(session.exec(select(ConnectedAccount).order_by(ConnectedAccount.platform, ConnectedAccount.id)).all())
    return [_serialize_account(r, container) for r in rows]


@router.post("/accounts/{platform}/connect")
def connect_account(
    platform: str,
    payload: ConnectAccountRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    plat = platform.lower().strip()
    try:
        connector = container.connectors.get(plat)
        account_id = payload.account_id.strip() or (
            f"{plat}:{_safe_slug(payload.account_label)}" if payload.account_label else plat
        )
        # Keep backward-compatible key when platform has no explicit label/multi-account prefix
        cred_key = account_id if account_id != plat else plat

        res = connector.connect(
            payload.account_label,
            {
                "account_id": cred_key,
                "access_token": payload.access_token,
                "refresh_token": payload.refresh_token,
                "site_url": payload.site_url,
                "extra": payload.extra,
            },
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    row = _sync_account_row(
        session,
        plat,
        res,
        connector.get_capabilities(),
        account_id=cred_key,
        auth_tier=payload.auth_tier or res.get("auth_tier", "scoped_token"),
        autonomy_level=payload.autonomy_level,
        site_url=payload.site_url,
    )
    container.vault.append_audit(
        "account_connected",
        {
            "account_id": row.account_id,
            "platform": plat,
            "status": row.status,
            "auth_tier": row.auth_tier,
            "autonomy_level": row.autonomy_level,
        },
    )
    return _serialize_account(row, container)


@router.post("/accounts/browser/add")
def add_browser_account(
    payload: BrowserAccountCreateRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    """Register any website account using an isolated persistent Chromium profile (Tier 3)."""
    slug = _safe_slug(payload.account_label)
    account_id = f"browser:{slug}"
    profile_dir = container.vault.browser_profiles_dir / slug
    profile_dir.mkdir(parents=True, exist_ok=True)
    connector = container.connectors.get("browser")
    res = connector.connect(
        payload.account_label,
        {
            "account_id": account_id,
            "site_url": payload.site_url,
            "extra": {"site_url": payload.site_url, "browser_profile_dir": str(profile_dir)},
        },
    )
    row = _sync_account_row(
        session,
        "browser",
        res,
        connector.get_capabilities(),
        account_id=account_id,
        auth_tier="browser_session",
        autonomy_level=payload.autonomy_level,
        site_url=payload.site_url,
        browser_profile_dir=str(profile_dir),
    )
    container.vault.append_audit(
        "browser_account_added",
        {"account_id": account_id, "site_url": payload.site_url},
    )
    return _serialize_account(row, container)


@router.patch("/accounts/{account_id:path}/autonomy")
def update_account_autonomy(
    account_id: str,
    payload: AccountAutonomyUpdate,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    row = session.exec(select(ConnectedAccount).where(ConnectedAccount.account_id == account_id)).first()
    if not row:
        raise HTTPException(status_code=404, detail=f"Account '{account_id}' not found.")
    row.autonomy_level = payload.autonomy_level
    if payload.is_frozen is not None:
        row.is_frozen = payload.is_frozen
        row.status = "frozen" if row.is_frozen else ("connected" if row.last_sync_at else "manual_only")
    session.add(row)
    session.commit()
    session.refresh(row)
    container.vault.append_audit(
        "account_autonomy_updated",
        {"account_id": row.account_id, "autonomy_level": row.autonomy_level, "is_frozen": row.is_frozen},
    )
    return _serialize_account(row, container)


@router.post("/accounts/{platform}/disconnect")
def disconnect_account(
    platform: str,
    account_id: str = "",
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    plat = platform.lower().strip()
    try:
        connector = container.connectors.get(plat)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    cred_key = account_id or plat
    try:
        res = connector.disconnect(cred_key)  # type: ignore[call-arg]
    except TypeError:
        res = connector.disconnect()
    container.secrets.delete_credentials(cred_key)
    row = _sync_account_row(session, plat, res, connector.get_capabilities(), account_id=cred_key)
    container.vault.append_audit("account_disconnected", {"platform": plat, "account_id": cred_key})
    return _serialize_account(row, container)


@router.post("/accounts/panic-revoke")
def panic_revoke_all(
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    """Emergency stop: freeze all connected accounts, purge in-memory secrets, and halt active desktop runs."""
    purge_info = container.secrets.panic_purge_memory()
    rows = list(session.exec(select(ConnectedAccount)).all())
    for row in rows:
        row.is_frozen = True
        row.status = "frozen"
        session.add(row)
    session.commit()

    desktop_stopped = container.desktop.emergency_stop("panic_revoke")
    container.vault.append_audit(
        "panic_revoke_triggered",
        {"frozen_accounts": len(rows), "desktop_stopped": desktop_stopped, **purge_info},
    )
    return {
        "status": "frozen",
        "frozen_accounts": len(rows),
        "desktop_stopped": desktop_stopped,
        **purge_info,
    }


@router.post("/accounts/panic-unfreeze")
def panic_unfreeze_all(
    request: Request,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    from app.core.security import is_true_loopback_request

    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Unfreezing the vault is localhost-only.")
    container.secrets.set_frozen(False)
    rows = list(session.exec(select(ConnectedAccount)).all())
    for row in rows:
        row.is_frozen = False
        if row.auth_tier == "manual_only":
            row.status = "manual_only"
        else:
            row.status = "connected" if row.last_sync_at else "disconnected"
        session.add(row)
    session.commit()
    container.vault.append_audit("panic_unfreeze", {"unfrozen_accounts": len(rows)})
    return {"status": "active", "unfrozen_accounts": len(rows)}


@router.post("/accounts/oauth/start/google")
def start_google_oauth(
    account_label: str = "Google Personal",
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not container.settings.google_client_id:
        raise HTTPException(
            status_code=400,
            detail="Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in personal/secrets/.env.local to enable one-click Google OAuth PKCE.",
        )
    data = build_google_pkce_auth_url(
        client_id=container.settings.google_client_id,
        redirect_uri=container.settings.google_redirect_uri,
        scopes=GOOGLE_DEFAULT_SCOPES,
    )
    _PKCE_STATES[data["state"]] = {
        "code_verifier": data["code_verifier"],
        "account_label": account_label,
    }
    return {"auth_url": data["auth_url"], "state": data["state"], "scopes": data["scopes"]}


@router.get("/accounts/oauth/callback/google")
def google_oauth_callback(
    code: str,
    state: str,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    saved = _PKCE_STATES.pop(state, None)
    if not saved:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state.")
    try:
        token_data = exchange_google_code(
            client_id=container.settings.google_client_id,
            client_secret=container.settings.google_client_secret,
            redirect_uri=container.settings.google_redirect_uri,
            code=code,
            code_verifier=saved["code_verifier"],
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Google token exchange failed: {exc}") from exc

    label = saved["account_label"]
    for plat in ("gmail", "calendar", "drive"):
        conn = container.connectors.get(plat)
        res = conn.connect(
            label,
            {
                "account_id": plat,
                "access_token": token_data["access_token"],
                "refresh_token": token_data.get("refresh_token", ""),
                "extra": {"expires_at": token_data.get("expires_at"), "scopes": GOOGLE_DEFAULT_SCOPES},
            },
        )
        _sync_account_row(session, plat, res, conn.get_capabilities(), account_id=plat, auth_tier="oauth")

    container.vault.append_audit("google_oauth_connected", {"account_label": label})
    return {"status": "connected", "platforms": ["gmail", "calendar", "drive"], "account_label": label}


@router.post("/accounts/browser/{account_id:path}/open-login")
def open_browser_login(
    account_id: str,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    row = session.exec(select(ConnectedAccount).where(ConnectedAccount.account_id == account_id)).first()
    if not row:
        raise HTTPException(status_code=404, detail=f"Account '{account_id}' not found.")
    return container.browser.launch_login_window(
        account_id=row.account_id,
        site_url=row.site_url or "https://example.com",
    )


@router.get("/cloudflare/zones")
def list_cloudflare_zones(
    account_id: str = "",
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    try:
        return container.connectors.get("cloudflare").read("zones", account_id=account_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/cloudflare/dns")
def list_cloudflare_dns(
    zone_id: str,
    account_id: str = "",
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    try:
        return container.connectors.get("cloudflare").read("dns_records", zone_id=zone_id, account_id=account_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/cloudflare/propose-dns")
def propose_cloudflare_dns_update(
    payload: CloudflareDnsUpdateRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    approval = container.approvals.enqueue(
        session=session,
        action_type="cloudflare_dns_update",
        target_platform="cloudflare",
        target_account=payload.zone_name or payload.zone_id,
        account_id=payload.account_id or "cloudflare",
        summary=f"Cloudflare DNS {payload.record_type} {payload.name} → {payload.content}",
        payload=payload.model_dump(),
        source_refs=[f"cloudflare:{payload.zone_id}"],
    )
    return {"approval_id": approval.id, "risk_tier": approval.risk_tier, "status": approval.status}


@router.get("/instagram/media")
def list_instagram_media(
    account_id: str = "",
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    try:
        return container.connectors.get("instagram").read("media", account_id=account_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/github/repos")
def list_github_repos(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    gh = container.connectors.get("github")
    if gh.health_check().get("status") != "connected":
        return {"platform": "github", "resource": "repos", "items": [], "connected": False}
    try:
        return gh.read("repos")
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
        account_id="github",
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
