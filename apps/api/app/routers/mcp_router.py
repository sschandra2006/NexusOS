from __future__ import annotations

import sys
from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException, Request
from app.core.security import is_true_loopback_request

from app.connectors.mcp_catalog import (
    BUILTIN_MCP_CATALOG,
    build_client_export_snippets,
    get_catalog_preset,
    probe_and_hash_tools,
)
from app.core.config import REPO_ROOT
from app.deps import AppContainer, get_container
from app.mcp_server import TOOL_DEFS
from app.models.schemas import McpServerEntryRequest, McpTokenSaveRequest

router = APIRouter(prefix="/api/mcp", tags=["universal-mcp"])


def _load_registry(container: AppContainer) -> Dict[str, Any]:
    reg = container.vault.read_json("mcp_registry.json", {"version": 1, "servers": []})
    if not isinstance(reg, dict):
        return {"version": 1, "servers": []}
    reg.setdefault("version", 1)
    reg.setdefault("servers", [])
    return reg


def _vault_cred_key(server_id: str, vault_key: str = "") -> str:
    return (vault_key or f"mcp:{server_id}").strip()


def _public_server(entry: Dict[str, Any], container: AppContainer) -> Dict[str, Any]:
    out = dict(entry)
    vk = str(out.get("vault_key") or "")
    has_token = False
    if vk:
        creds = container.secrets.get_credentials(vk)
        has_token = bool(creds and creds.get("access_token"))
    out["has_token"] = has_token
    out["pinned_tool_count"] = len(out.get("schema_sha256_pins") or {})
    return out


@router.get("/info")
def mcp_info(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    py_exe = sys.executable
    api_dir = str(REPO_ROOT / "apps" / "api")
    agy_cmd = f'agy mcp add nexus -- "{py_exe}" -m app.mcp_server'
    registry = _load_registry(container)
    return {
        "server_name": "nexus-universal-mcp",
        "version": "0.3.0",
        "transport": "stdio",
        "working_dir": api_dir,
        "python_executable": py_exe,
        "agy_add_command": agy_cmd,
        "security_guarantee": "Opaque account_id handles only — raw passwords, API keys, refresh tokens, and cookies are NEVER returned to MCP clients.",
        "tools": TOOL_DEFS,
        "federated_servers": [_public_server(s, container) for s in registry.get("servers", [])],
    }


@router.get("/catalog")
def mcp_catalog(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    registry = _load_registry(container)
    installed_map = {str(s.get("id")): _public_server(s, container) for s in registry.get("servers", [])}
    items = []
    for preset in BUILTIN_MCP_CATALOG:
        sid = preset["id"]
        inst = installed_map.get(sid)
        items.append({
            **preset,
            "installed": inst is not None,
            "status": inst.get("status", "pending_auth" if preset.get("vault_key") else "available") if inst else "available",
            "enabled": bool(inst.get("enabled", False)) if inst else False,
            "has_token": bool(inst.get("has_token", False)) if inst else False,
            "pinned_tool_count": int(inst.get("pinned_tool_count", 0)) if inst else 0,
            "last_error": inst.get("last_error", "") if inst else "",
        })
    custom = [s for sid, s in installed_map.items() if get_catalog_preset(sid) is None]
    return {"catalog": items, "custom_servers": custom}


@router.post("/registry")
def upsert_federated_server(
    payload: McpServerEntryRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="MCP registry changes are localhost-only.")
    registry = _load_registry(container)
    existing = next((s for s in registry["servers"] if s.get("id") == payload.id), None)
    data = payload.model_dump()
    # Preserve existing pins & status safely; newly added servers start disabled until verified
    if existing is not None:
        data["schema_sha256_pins"] = dict(existing.get("schema_sha256_pins") or {})
        data["status"] = existing.get("status") or ("pending_auth" if data.get("vault_key") else "unverified")
        data["last_error"] = existing.get("last_error") or ""
        if not payload.enabled:
            data["enabled"] = False
    else:
        data["schema_sha256_pins"] = {}
        data["enabled"] = False
        data["status"] = "pending_auth" if (data.get("vault_key") or data.get("transport") == "streamable_http") else "unverified"
        data["last_error"] = ""

    servers = [s for s in registry["servers"] if s.get("id") != payload.id]
    servers.append(data)
    registry["servers"] = servers
    container.vault.write_json("mcp_registry.json", registry)
    container.vault.append_audit("mcp_server_registered", {"id": payload.id, "transport": data["transport"], "status": data["status"]})
    return {"version": registry["version"], "servers": [_public_server(s, container) for s in servers]}


@router.post("/registry/{server_id}/token")
def save_mcp_server_token(
    server_id: str,
    body: McpTokenSaveRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="MCP tokens can only be saved locally on Desktop.")
    registry = _load_registry(container)
    entry = next((s for s in registry["servers"] if s.get("id") == server_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"MCP server '{server_id}' not found. Click Add first.")
    tok = body.token.strip()
    prefix = str(entry.get("token_prefix") or "")
    if prefix and not tok.startswith(prefix):
        raise HTTPException(status_code=400, detail=f"Token for '{server_id}' must start with '{prefix}'.")
    vk = _vault_cred_key(server_id, str(entry.get("vault_key") or ""))
    entry["vault_key"] = vk
    container.secrets.set_credentials(
        vk,
        {"mode": "scoped_token", "access_token": tok, "account_label": entry.get("name") or server_id, "scopes": entry.get("requested_permissions") or []},
    )
    entry["status"] = "unverified"
    entry["last_error"] = ""
    container.vault.write_json("mcp_registry.json", registry)
    container.vault.append_audit("mcp_server_token_saved", {"id": server_id, "vault_key": vk})
    return {"ok": True, "id": server_id, "has_token": True, "status": entry["status"]}


@router.post("/registry/{server_id}/verify")
def verify_mcp_server(
    server_id: str,
    request: Request,
    force_repin: bool = False,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="MCP verification is localhost-only.")
    registry = _load_registry(container)
    entry = next((s for s in registry["servers"] if s.get("id") == server_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"MCP server '{server_id}' not found.")
    vk = str(entry.get("vault_key") or "")
    tok = ""
    if vk:
        creds = container.secrets.get_credentials(vk)
        tok = str((creds or {}).get("access_token") or "")
    res = probe_and_hash_tools(entry, secret_token=tok, force_repin=force_repin)
    entry["status"] = res.get("status", "error")
    entry["last_error"] = str(res.get("error") or "")
    if res.get("ok"):
        entry["schema_sha256_pins"] = res.get("schema_sha256_pins") or {}
        entry["enabled"] = True
    elif res.get("status") == "halted":
        entry["enabled"] = False
    else:
        entry["enabled"] = False
    container.vault.write_json("mcp_registry.json", registry)
    container.vault.append_audit(
        "mcp_server_verified",
        {"id": server_id, "status": entry["status"], "tool_count": res.get("tool_count", 0)},
    )
    return {**res, "server": _public_server(entry, container)}


@router.get("/registry/{server_id}/exports")
def export_mcp_configs(
    server_id: str,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    registry = _load_registry(container)
    entry = next((s for s in registry["servers"] if s.get("id") == server_id), None)
    if entry is None:
        preset = get_catalog_preset(server_id)
        if preset is None:
            raise HTTPException(status_code=404, detail=f"MCP server '{server_id}' not found.")
        entry = preset
    return {"id": server_id, "secret_free": True, "exports": build_client_export_snippets(entry)}


@router.delete("/registry/{server_id}")
def delete_federated_server(
    server_id: str,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    registry = _load_registry(container)
    entry = next((s for s in registry["servers"] if s.get("id") == server_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"MCP server '{server_id}' not found.")
    vk = str(entry.get("vault_key") or "")
    if vk:
        try:
            container.secrets.delete_credentials(vk)
        except Exception:
            pass
    registry["servers"] = [s for s in registry["servers"] if s.get("id") != server_id]
    container.vault.write_json("mcp_registry.json", registry)
    container.vault.append_audit("mcp_server_removed", {"id": server_id})
    return registry
