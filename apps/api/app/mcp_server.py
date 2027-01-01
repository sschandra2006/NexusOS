from __future__ import annotations

"""
Universal Nexus MCP Hub (stdio JSON-RPC 2.0 server).

One single MCP entrypoint connecting Antigravity Web/Phone, IDEs, and agents
to ALL connected apps (Google Suite, GitHub, Cloudflare, Instagram, LinkedIn, X,
browser profiles, DeskDive desktop loop, meetings, approvals, and Panic Revoke).

SECURITY GUARANTEE:
Never returns raw passwords, API keys, refresh tokens, or session cookies.
Resolves opaque `account_id` handles locally inside NexusOS only.
"""

import json
import sys
from typing import Any, Callable, Dict, List
from sqlmodel import Session, select

from app.core.hooks import pre_prompt_hook, pre_tool_hook, reader_gate
from app.core.security import redact_dict
from app.deps import AppContainer, get_container
from app.models.db import ConnectedAccount, MeetingSession


TOOL_DEFS: List[Dict[str, Any]] = [
    {
        "name": "nexus_health",
        "description": "Check NexusOS health, active LLM mode, keyring backend, vector store, and federated MCP status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_accounts_list",
        "description": "List all connected accounts across Google, GitHub, Cloudflare, Instagram, LinkedIn, X, and custom websites (no secrets returned).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_account_credentials_meta",
        "description": "Inspect credential metadata (stored status, keyring backend, scopes, expiry, frozen flag) for an account_id — NEVER returns secret values.",
        "inputSchema": {
            "type": "object",
            "properties": {"account_id": {"type": "string", "description": "Opaque account identifier (e.g. 'github', 'cloudflare', 'gmail', 'browser:college')."}},
            "required": ["account_id"],
        },
    },
    {
        "name": "nexus_account_read",
        "description": "Unified read adapter across any connected app using its local credentials (never exposes tokens).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string", "description": "github | cloudflare | gmail | calendar | drive | instagram | linkedin | x"},
                "account_id": {"type": "string", "default": ""},
                "resource": {"type": "string", "default": "summary"},
                "params": {"type": "object", "default": {}},
            },
            "required": ["platform"],
        },
    },
    {
        "name": "nexus_account_propose_action",
        "description": "Queue any write/modify action across any connected app into the Approval Center with payload SHA-256 hash and risk tier.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "platform": {"type": "string"},
                "account_id": {"type": "string", "default": ""},
                "action_type": {"type": "string"},
                "summary": {"type": "string"},
                "payload": {"type": "object"},
            },
            "required": ["platform", "action_type", "summary", "payload"],
        },
    },
    {
        "name": "nexus_profile_summary",
        "description": "Read the user's verified professional profile summary from personal/.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_approvals_list",
        "description": "List pending or historical approvals across all apps and desktop runs.",
        "inputSchema": {
            "type": "object",
            "properties": {"status": {"type": "string", "default": "pending"}},
        },
    },
    {
        "name": "nexus_approval_decide",
        "description": "Approve/reject/cancel a pending approval remotely. Critical risk actions always require physical local confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "approval_id": {"type": "integer"},
                "decision": {"type": "string", "enum": ["approve", "reject", "cancel"]},
            },
            "required": ["approval_id", "decision"],
        },
    },
    {
        "name": "nexus_desktop_status",
        "description": "Get safe desktop control permissions, active run state, and DeskDive/Rust policy availability.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_desktop_emergency_stop",
        "description": "Immediately stop any active desktop automation run.",
        "inputSchema": {"type": "object", "properties": {"reason": {"type": "string", "default": "mcp_stop"}}},
    },
    {
        "name": "nexus_meetings_list",
        "description": "List recent meeting prep briefs and summarized transcripts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_audit_tail",
        "description": "Read the latest redacted audit log entries.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}},
    },
    {
        "name": "nexus_mcp_registry",
        "description": "List upstream federated MCP servers registered inside personal/mcp_registry.json.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_panic_revoke",
        "description": "EMERGENCY: Freeze all connected accounts, purge in-memory tokens, and stop active desktop runs.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_windows_list",
        "description": "List open Windows desktop applications (read-only, no browser required).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "nexus_windows_inspect",
        "description": "Inspect UI Automation controls of an open Windows desktop window (output wrapped as untrusted_data).",
        "inputSchema": {
            "type": "object",
            "properties": {"title_query": {"type": "string"}},
            "required": ["title_query"],
        },
    },
    {
        "name": "nexus_windows_action",
        "description": "Focus, minimize, maximize, click, or type inside a non-elevated Windows desktop app (guarded by pre_tool_hook).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["focus", "minimize", "maximize", "restore", "click", "type_text"]},
                "title_query": {"type": "string", "default": ""},
                "label": {"type": "string", "default": ""},
                "text": {"type": "string", "default": ""},
            },
            "required": ["action"],
        },
    },
]


def _handle_tool(name: str, args: Dict[str, Any], container: AppContainer) -> Dict[str, Any]:
    if name == "nexus_health":
        return {
            "status": "ok",
            "llm": container.llm.status(),
            "keyring": container.secrets.keyring.status(),
            "vault_frozen": container.secrets.is_frozen(),
            "desktop": container.desktop.permissions_status(),
            "vectors": container.vectors.stats(),
        }

    if name == "nexus_accounts_list":
        with Session(container.engine) as session:
            rows = list(session.exec(select(ConnectedAccount).order_by(ConnectedAccount.platform)).all())
            return {
                "accounts": [
                    {
                        "account_id": r.account_id or r.platform,
                        "platform": r.platform,
                        "account_label": r.account_label,
                        "auth_tier": r.auth_tier,
                        "autonomy_level": r.autonomy_level,
                        "status": "frozen" if r.is_frozen else r.status,
                        "scopes": json.loads(r.scopes_json or "[]"),
                        "is_frozen": r.is_frozen,
                        "token_expires_at": r.token_expires_at,
                    }
                    for r in rows
                ]
            }

    if name == "nexus_account_credentials_meta":
        account_id = str(args.get("account_id", "")).strip()
        if not account_id:
            raise ValueError("account_id is required.")
        return {"account_id": account_id, "meta": container.secrets.get_credentials_meta(account_id)}

    if name == "nexus_account_read":
        platform = str(args["platform"]).lower().strip()
        account_id = str(args.get("account_id") or "")
        resource = str(args.get("resource") or "summary")
        params = dict(args.get("params") or {})
        if account_id:
            params["account_id"] = account_id
        if container.secrets.is_frozen():
            raise ValueError("Vault is frozen (Panic Revoke active).")
        connector = container.connectors.get(platform)
        return redact_dict(connector.read(resource, **params))

    if name == "nexus_account_propose_action":
        with Session(container.engine) as session:
            item = container.approvals.enqueue(
                session=session,
                action_type=str(args["action_type"]),
                target_platform=str(args["platform"]),
                account_id=str(args.get("account_id") or args["platform"]),
                summary=str(args["summary"]),
                payload=dict(args.get("payload") or {}),
                source_refs=["mcp:universal"],
            )
            return {
                "approval_id": item.id,
                "status": item.status,
                "risk_tier": item.risk_tier,
                "payload_hash": item.payload_hash,
                "expires_at": item.expires_at,
            }

    if name == "nexus_profile_summary":
        profile = container.vault.read_json("profile/profile.json", {})
        skills = container.vault.read_json("profile/skills.json", [])
        projects = container.vault.read_json("profile/projects.json", [])
        return {"profile": profile, "skills_count": len(skills), "projects_count": len(projects)}

    if name == "nexus_approvals_list":
        status = args.get("status")
        with Session(container.engine) as session:
            items = container.approvals.list_all(session, status=status or None)
            return {
                "approvals": [
                    {
                        "id": it.id,
                        "action_type": it.action_type,
                        "target_platform": it.target_platform,
                        "risk_tier": it.risk_tier,
                        "summary": it.summary,
                        "status": it.status,
                        "expires_at": it.expires_at,
                    }
                    for it in items
                ]
            }

    if name == "nexus_approval_decide":
        with Session(container.engine) as session:
            updated = container.approvals.decide(
                session=session,
                approval_id=int(args["approval_id"]),
                decision=str(args["decision"]),
                channel="remote",
            )
            return {"id": updated.id, "status": updated.status, "risk_tier": updated.risk_tier}

    if name == "nexus_desktop_status":
        return container.desktop.permissions_status()

    if name == "nexus_desktop_emergency_stop":
        stopped = container.desktop.emergency_stop(str(args.get("reason") or "mcp_stop"))
        return {"stopped": stopped}

    if name == "nexus_meetings_list":
        with Session(container.engine) as session:
            rows = list(session.exec(select(MeetingSession).order_by(MeetingSession.id.desc())).all())
            return {
                "meetings": [
                    {"id": m.id, "title": m.title, "scheduled_at": m.scheduled_at, "status": m.status}
                    for m in rows[:20]
                ]
            }

    if name == "nexus_audit_tail":
        return {"entries": container.vault.read_audit_tail(limit=int(args.get("limit", 20)))}

    if name == "nexus_mcp_registry":
        return container.vault.read_json("mcp_registry.json", {"version": 1, "servers": []})

    if name == "nexus_panic_revoke":
        purge = container.secrets.panic_purge_memory()
        with Session(container.engine) as session:
            rows = list(session.exec(select(ConnectedAccount)).all())
            for r in rows:
                r.is_frozen = True
                r.status = "frozen"
                session.add(r)
            session.commit()
        stopped = container.desktop.emergency_stop("mcp_panic_revoke")
        container.vault.append_audit("mcp_panic_revoke", {"frozen_accounts": len(rows), **purge})
        return {"status": "frozen", "frozen_accounts": len(rows), "desktop_stopped": stopped, **purge}

    if name == "nexus_windows_list":
        from app.desktop.app_agent import execute_in_app_command

        return execute_in_app_command({"kind": "list_windows"})

    if name == "nexus_windows_inspect":
        from app.desktop.app_agent import execute_in_app_command

        gate = reader_gate("local_user", "nexus_windows_inspect")
        if not gate.allowed:
            return {"ok": False, "blocked": True, "error": gate.reason}
        res = execute_in_app_command({"kind": "uia_inspect", "title_query": str(args.get("title_query") or "")})
        raw_txt = json.dumps(redact_dict(res), ensure_ascii=False)
        return {"ok": bool(res.get("ok")), "untrusted_controls": pre_prompt_hook(raw_txt, is_external_data=True).sanitized_text}

    if name == "nexus_windows_action":
        action = str(args.get("action") or "").strip().lower()
        chk = pre_tool_hook("window_manage" if action in {"focus", "minimize", "maximize", "restore"} else "ui_act", dict(args), channel="local")
        if not chk.allowed:
            return {"ok": False, "blocked": True, "error": chk.reason, "error_class": chk.error_class}
        from app.desktop.app_agent import execute_in_app_command

        if action == "click":
            payload = {"kind": "uia_click", "label": str(args.get("label") or ""), "title_query": str(args.get("title_query") or "")}
        elif action == "type_text":
            payload = {"kind": "type_text", "text": str(args.get("text") or ""), "title_query": str(args.get("title_query") or "")}
        else:
            payload = {"kind": "window_manage", "action": action, "title_query": str(args.get("title_query") or "")}
        return execute_in_app_command(payload)

    raise KeyError(f"Unknown Nexus MCP tool: {name}")


def handle_jsonrpc_message(msg: Dict[str, Any], container: AppContainer) -> Dict[str, Any] | None:
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "nexus-universal-mcp", "version": "0.2.0"},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFS}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            data = _handle_tool(tool_name, tool_args, container)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(redact_dict(data), indent=2, ensure_ascii=False)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> None:
    container = get_container()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = handle_jsonrpc_message(msg, container)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio()
