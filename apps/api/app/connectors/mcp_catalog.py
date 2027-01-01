from __future__ import annotations

"""
Portable, zero-hardcoded-path MCP Catalog, Schema SHA-256 Pinning & Secret-Free Config Exporter.

Security guarantees:
- NEVER stores or emits raw API tokens in `mcp_registry.json`, logs, or exported client configs.
- Detects tool-poisoning / rug-pull drift via canonical SHA-256 hashes per tool definition;
  any mismatch flips server status to `"halted"` until the user explicitly re-reviews & approves.
- Rejects raw shell commands (`cmd`, `powershell`, `bash`, `sh`) as stdio MCP entrypoints.
- 100% portable: optional local plugins use env vars / PATH lookup, never hardcoded personal drives.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.hooks import sha256_text

_FORBIDDEN_STDIO_BINS = frozenset({
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "bash", "bash.exe", "sh", "zsh", "eval", "wscript", "cscript",
})

BUILTIN_MCP_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "kaggle",
        "name": "Kaggle",
        "transport": "streamable_http",
        "endpoint": "https://www.kaggle.com/mcp",
        "vault_key": "kaggle_api_token",
        "token_prefix": "KGAT_",
        "setup_url": "https://www.kaggle.com/settings",
        "risk_tier": "medium",
        "description": "Official Kaggle remote MCP for datasets, notebooks, models, and competitions.",
        "requested_permissions": [
            "network:www.kaggle.com",
            "read:datasets",
            "read:notebooks",
            "write:notebooks",
        ],
        "handoff_note": (
            "1. Open kaggle.com/settings -> API -> Generate New Token (starts with KGAT_).\n"
            "2. Paste it into the Nexus Vault field below (never into chat).\n"
            "3. Click Verify to pin tool hashes and enable Kaggle."
        ),
    },
    {
        "id": "cloudflare",
        "name": "Cloudflare",
        "transport": "streamable_http",
        "endpoint": "https://mcp.cloudflare.com/mcp",
        "vault_key": "cloudflare_api_token",
        "token_prefix": "",
        "setup_url": "https://dash.cloudflare.com/profile/api-tokens",
        "risk_tier": "high",
        "description": "Cloudflare MCP using a least-privilege scoped API token (never Global API Key).",
        "requested_permissions": [
            "network:mcp.cloudflare.com",
            "read:zones",
            "read:workers",
            "read:dns",
        ],
        "handoff_note": (
            "1. Create a scoped API token at dash.cloudflare.com/profile/api-tokens.\n"
            "2. Paste it into the Nexus Vault field below (never Global API Key).\n"
            "3. Click Verify to pin tool hashes and enable Cloudflare."
        ),
    },
    {
        "id": "github",
        "name": "GitHub",
        "transport": "streamable_http",
        "endpoint": "https://api.githubcopilot.com/mcp/",
        "vault_key": "github_mcp_token",
        "token_prefix": "",
        "setup_url": "https://github.com/settings/tokens",
        "risk_tier": "medium",
        "description": "GitHub MCP for repositories, issues, and pull requests using a fine-grained PAT.",
        "requested_permissions": [
            "network:api.githubcopilot.com",
            "read:repos",
            "read:issues",
            "read:pull_requests",
        ],
        "handoff_note": (
            "1. Create a fine-grained PAT at github.com/settings/tokens.\n"
            "2. Paste it into the Nexus Vault field below.\n"
            "3. Click Verify to pin tool hashes and enable GitHub."
        ),
    },
    {
        "id": "rea",
        "name": "Research Engine (REA)",
        "transport": "stdio",
        "command": "node",
        "args": [],
        "env": {"REA_MCP_TOOL_PROFILE": "web-research", "REA_AUTHORITY_PROFILE": "clean-room"},
        "vault_key": "",
        "token_prefix": "",
        "setup_url": "https://github.com/morluto/rea",
        "risk_tier": "medium",
        "description": "Optional local stdio research & reverse-engineering MCP (auto-detects REA_DIR or PATH).",
        "requested_permissions": [
            "local_subprocess:node",
            "read:public_docs",
        ],
        "handoff_note": (
            "Optional plugin: set REA_DIR to your local clone (containing scripts/rea.mjs), "
            "or install rea-agents on PATH, then click Verify."
        ),
    },
]


def get_catalog_preset(server_id: str) -> Optional[Dict[str, Any]]:
    sid = (server_id or "").strip().lower()
    for item in BUILTIN_MCP_CATALOG:
        if item["id"] == sid:
            return dict(item)
    return None


def compute_tool_pins(tools: List[Dict[str, Any]]) -> Dict[str, str]:
    """Canonical SHA-256 fingerprint per MCP tool (anti-tool-poisoning / rug-pull pin)."""
    pins: Dict[str, str] = {}
    for t in tools or []:
        name = str(t.get("name") or "").strip()
        if not name:
            continue
        canonical = json.dumps(
            {
                "name": name,
                "description": str(t.get("description") or ""),
                "inputSchema": t.get("inputSchema") or {},
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        pins[name] = sha256_text(canonical)
    return pins


def check_pin_drift(saved_pins: Dict[str, str], current_pins: Dict[str, str]) -> Tuple[bool, List[str]]:
    """Return (has_drift, changed_tool_names). Empty saved_pins means initial pin (no drift)."""
    if not saved_pins:
        return False, []
    changed: List[str] = []
    for name, old_hash in saved_pins.items():
        if name not in current_pins or current_pins[name] != old_hash:
            changed.append(name)
    for name in current_pins:
        if name not in saved_pins:
            changed.append(name)
    return len(changed) > 0, sorted(set(changed))


def _resolve_stdio_command(entry: Dict[str, Any]) -> Tuple[str, List[str]]:
    cmd = str(entry.get("command") or "").strip()
    args = [str(a) for a in (entry.get("args") or [])]
    if entry.get("id") == "rea" and not args:
        rea_dir = (os.environ.get("REA_DIR") or "").strip()
        if rea_dir:
            script = Path(rea_dir) / "scripts" / "rea.mjs"
            if script.exists():
                return "node", [str(script), "mcp"]
        rea_bin = shutil.which("rea") or shutil.which("rea-agents")
        if rea_bin:
            return rea_bin, ["mcp"]
    return cmd, args


def _rpc_fetch_tools_http(endpoint: str, token: str, timeout_sec: float = 10.0) -> List[Dict[str, Any]]:
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    init_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "nexusos", "version": "0.3.0"},
        },
    }
    list_body = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    with httpx.Client(timeout=timeout_sec) as client:
        client.post(endpoint, headers=headers, json=init_body)
        resp = client.post(endpoint, headers=headers, json=list_body)
        resp.raise_for_status()
        data = resp.json()
    tools = (data.get("result") or {}).get("tools") or []
    return [t for t in tools if isinstance(t, dict)]


def _rpc_fetch_tools_stdio(cmd: str, args: List[str], env_extra: Dict[str, str], timeout_sec: float = 8.0) -> List[Dict[str, Any]]:
    env = dict(os.environ)
    for k, v in (env_extra or {}).items():
        if not any(sk in k.lower() for sk in ("token", "secret", "password", "api_key")):
            env[str(k)] = str(v)
    init_line = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "nexusos", "version": "0.3.0"},
        },
    })
    list_line = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    proc = subprocess.run(
        [cmd, *args],
        input=f"{init_line}\n{list_line}\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_sec,
        shell=False,
    )
    tools: List[Dict[str, Any]] = []
    for raw in (proc.stdout or "").splitlines():
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        if msg.get("id") == 2 and isinstance((msg.get("result") or {}).get("tools"), list):
            tools = [t for t in msg["result"]["tools"] if isinstance(t, dict)]
            break
    if not tools and proc.returncode != 0:
        raise RuntimeError((proc.stderr or "stdio MCP exited non-zero")[:200])
    return tools


def probe_and_hash_tools(
    entry: Dict[str, Any],
    *,
    secret_token: str = "",
    force_repin: bool = False,
) -> Dict[str, Any]:
    """Verify reachability, compute SHA-256 tool pins, and halt on schema drift."""
    transport = str(entry.get("transport") or "stdio")
    saved_pins: Dict[str, str] = dict(entry.get("schema_sha256_pins") or {})

    if transport == "streamable_http":
        endpoint = str(entry.get("endpoint") or "").strip()
        if not endpoint.startswith("https://"):
            return {"ok": False, "status": "error", "error": "Remote MCP endpoint must use https://"}
        if entry.get("vault_key") and not secret_token:
            return {
                "ok": False,
                "status": "pending_auth",
                "error": "Token not saved yet in Windows Credential Manager.",
                "handoff_note": str(entry.get("handoff_note") or ""),
            }
        try:
            tools = _rpc_fetch_tools_http(endpoint, secret_token)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status = "pending_auth" if code in {401, 403} else "error"
            return {"ok": False, "status": status, "error": f"HTTP {code} from MCP endpoint."}
        except Exception as exc:
            return {"ok": False, "status": "error", "error": str(exc)[:200]}
    else:
        cmd, args = _resolve_stdio_command(entry)
        if not cmd or Path(cmd).name.lower() in _FORBIDDEN_STDIO_BINS:
            return {"ok": False, "status": "error", "error": f"Forbidden or missing stdio command '{cmd}'."}
        if not args and entry.get("id") == "rea":
            return {
                "ok": False,
                "status": "pending_auth",
                "error": "REA not detected yet. Set REA_DIR or install rea-agents on PATH.",
                "handoff_note": str(entry.get("handoff_note") or ""),
            }
        resolved_exe = shutil.which(cmd) or (cmd if Path(cmd).exists() else "")
        if not resolved_exe:
            return {"ok": False, "status": "error", "error": f"Executable not found on PATH: '{cmd}'."}
        try:
            tools = _rpc_fetch_tools_stdio(resolved_exe, args, dict(entry.get("env") or {}))
        except Exception as exc:
            return {"ok": False, "status": "error", "error": str(exc)[:200]}

    current_pins = compute_tool_pins(tools)
    if not force_repin:
        drifted, changed = check_pin_drift(saved_pins, current_pins)
        if drifted:
            return {
                "ok": False,
                "status": "halted",
                "error": f"Tool schema drift detected on: {', '.join(changed[:8])}. Re-review permissions to approve.",
                "changed_tools": changed,
                "tool_count": len(current_pins),
                "schema_sha256_pins": saved_pins,
            }

    return {
        "ok": True,
        "status": "active",
        "tool_count": len(current_pins),
        "tools": sorted(current_pins.keys()),
        "schema_sha256_pins": current_pins,
    }


def build_client_export_snippets(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Generate secret-free MCP config snippets for local coding tools (ZERO raw tokens)."""
    sid = str(entry.get("id") or "custom")
    transport = str(entry.get("transport") or "stdio")
    env_var = f"{sid.upper().replace('-', '_')}_TOKEN"

    if transport == "streamable_http":
        url = str(entry.get("endpoint") or "")
        return {
            "antigravity": {
                "mcpServers": {
                    sid: {"serverUrl": url, "note": "Click Authenticate in Plugins > Installed > MCP Servers"}
                }
            },
            "gemini_cli": {
                "mcpServers": {
                    sid: {"httpUrl": url, "headers": {"Authorization": f"Bearer ${{{env_var}}}"}}
                }
            },
            "claude_code": f"claude mcp add --transport http {sid} {url}",
            "codex_cli": f'codex mcp add {sid} --url {url} --bearer-token-env-var {env_var}',
            "vscode": {
                "inputs": [
                    {"type": "promptString", "id": f"{sid}-token", "description": f"Enter {sid} token", "password": True}
                ],
                "servers": {
                    sid: {"type": "http", "url": url, "headers": {"Authorization": f"Bearer ${{input:{sid}-token}}"}}
                },
            },
        }

    cmd, args = _resolve_stdio_command(entry)
    env_clean = {k: v for k, v in (entry.get("env") or {}).items() if not any(s in k.lower() for s in ("token", "secret", "key", "password"))}
    block: Dict[str, Any] = {"command": cmd, "args": args}
    if env_clean:
        block["env"] = env_clean
    return {
        "antigravity": {"mcpServers": {sid: block}},
        "gemini_cli": {"mcpServers": {sid: block}},
        "claude_code": f'claude mcp add {sid} -- {cmd} {" ".join(args)}'.strip(),
        "codex_cli": f'codex mcp add {sid} -- {cmd} {" ".join(args)}'.strip(),
        "vscode": {"servers": {sid: {"type": "stdio", **block}}},
    }
