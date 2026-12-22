from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException

from app.core.config import REPO_ROOT
from app.deps import AppContainer, get_container
from app.mcp_server import TOOL_DEFS
from app.models.schemas import McpServerEntryRequest

router = APIRouter(prefix="/api/mcp", tags=["universal-mcp"])


@router.get("/info")
def mcp_info(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    py_exe = sys.executable
    api_dir = str(REPO_ROOT / "apps" / "api")
    agy_cmd = f'agy mcp add nexus -- "{py_exe}" -m app.mcp_server'
    registry = container.vault.read_json("mcp_registry.json", {"version": 1, "servers": []})
    return {
        "server_name": "nexus-universal-mcp",
        "version": "0.2.0",
        "transport": "stdio",
        "working_dir": api_dir,
        "python_executable": py_exe,
        "agy_add_command": agy_cmd,
        "security_guarantee": "Opaque account_id handles only — raw passwords, API keys, refresh tokens, and cookies are NEVER returned to MCP clients.",
        "tools": TOOL_DEFS,
        "federated_servers": registry.get("servers", []),
    }


@router.post("/registry")
def upsert_federated_server(
    payload: McpServerEntryRequest,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    registry = container.vault.read_json("mcp_registry.json", {"version": 1, "servers": []})
    servers = [s for s in registry.get("servers", []) if s.get("id") != payload.id]
    servers.append(payload.model_dump())
    registry["servers"] = servers
    container.vault.write_json("mcp_registry.json", registry)
    container.vault.append_audit("mcp_server_registered", {"id": payload.id, "enabled": payload.enabled})
    return registry


@router.delete("/registry/{server_id}")
def delete_federated_server(
    server_id: str,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    registry = container.vault.read_json("mcp_registry.json", {"version": 1, "servers": []})
    before = len(registry.get("servers", []))
    registry["servers"] = [s for s in registry.get("servers", []) if s.get("id") != server_id]
    if len(registry["servers"]) == before:
        raise HTTPException(status_code=404, detail=f"MCP server '{server_id}' not found.")
    container.vault.write_json("mcp_registry.json", registry)
    return registry
