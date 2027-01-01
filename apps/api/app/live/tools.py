from __future__ import annotations

import sys
from typing import Any, Dict, List
from sqlmodel import Session

from app.core.security import redact_dict
from app.desktop.capture import capture_window_jpeg, render_practice_window_image
from app.desktop.policy import transform_crop_to_screen, verify_desktop_action
from app.desktop.win_input import (
    send_double_click,
    send_drag,
    send_hotkey,
    send_left_click,
    send_right_click,
    send_scroll,
    send_unicode_text,
)


def build_live_tool_declarations() -> List[Dict[str, Any]]:
    """
    Build NON_BLOCKING tool declarations for gemini-4-live.
    Every declaration sets behavior='NON_BLOCKING' so both minimal and background-reasoning
    modes (low/medium/high) work cleanly without protocol errors.
    """
    return [
        {
            "name": "desktop_act",
            "behavior": "NON_BLOCKING",
            "description": (
                "Execute or propose one safe action on the user's selected window. "
                "Supports click, double_click, right_click, drag, type_text, scroll, hotkey, wait. "
                "Blocked in Guide Mode and on elevated/sensitive targets."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "action": {
                        "type": "STRING",
                        "enum": ["click", "double_click", "right_click", "drag", "type_text", "scroll", "hotkey", "wait"],
                    },
                    "target": {"type": "STRING"},
                    "expected_change": {"type": "STRING"},
                    "reason": {"type": "STRING"},
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                    "to_x": {"type": "NUMBER"},
                    "to_y": {"type": "NUMBER"},
                    "text": {"type": "STRING"},
                    "delta": {"type": "INTEGER"},
                    "keys": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["action", "target", "expected_change", "reason"],
            },
        },
        {
            "name": "overlay_annotate",
            "behavior": "NON_BLOCKING",
            "description": "Draw a capture-excluded visual pointer or highlight box directly on screen to guide the user (no OS input).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "kind": {"type": "STRING", "enum": ["pointer", "box"]},
                    "x": {"type": "NUMBER"},
                    "y": {"type": "NUMBER"},
                    "width": {"type": "NUMBER"},
                    "height": {"type": "NUMBER"},
                    "label": {"type": "STRING"},
                },
                "required": ["kind", "x", "y", "label"],
            },
        },
        {
            "name": "nexus_account_read",
            "behavior": "NON_BLOCKING",
            "description": "Read sanitized metadata or permitted data from a connected personal app (NEVER returns raw passwords or tokens).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "platform": {"type": "STRING"},
                    "account_id": {"type": "STRING"},
                    "resource": {"type": "STRING"},
                },
                "required": ["platform"],
            },
        },
        {
            "name": "nexus_propose_action",
            "behavior": "NON_BLOCKING",
            "description": "Queue any external account write/email/post/DNS action into NEXUS Approval Center for user approval.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "platform": {"type": "STRING"},
                    "action_type": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                    "payload": {"type": "OBJECT"},
                },
                "required": ["platform", "action_type", "summary"],
            },
        },
        {
            "name": "session_pause",
            "behavior": "NON_BLOCKING",
            "description": "Pause the active Co-Pilot session and hand control back to the user.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"reason": {"type": "STRING"}},
                "required": ["reason"],
            },
        },
    ]


def execute_live_tool(
    name: str,
    args: Dict[str, Any],
    container,
    *,
    mode: str = "guide",
    hwnd: str = "practice://window",
) -> Dict[str, Any]:
    """Dispatch a Gemini 4 Live tool call through NEXUS policy gates and secret redaction."""
    if name == "session_pause":
        reason = str(args.get("reason") or "model_paused")
        container.desktop.emergency_stop(reason)
        container.overlay.set_status_pill(f"Paused: {reason}", state="stopped")
        return {"paused": True, "reason": reason}

    if name == "overlay_annotate":
        x = max(0.0, min(1.0, float(args.get("x", 0.5))))
        y = max(0.0, min(1.0, float(args.get("y", 0.5))))
        w_norm = max(0.0, min(1.0, float(args.get("width", 0.0))))
        h_norm = max(0.0, min(1.0, float(args.get("height", 0.0))))
        label = str(args.get("label") or "")[:80]
        kind = str(args.get("kind") or "pointer")

        if hwnd == "practice://window":
            sx, sy = round(x * 640), round(y * 360)
            sw, sh = round(w_norm * 640), round(h_norm * 360)
        else:
            try:
                _, meta = capture_window_jpeg(hwnd)
                pt = transform_crop_to_screen(x, y, meta["crop_rect"], tuple(meta["monitor_origin"]), float(meta["dpi_scale"]))
                sx, sy = pt["x"], pt["y"]
                sw = round(w_norm * meta["crop_rect"]["width"] * float(meta["dpi_scale"]))
                sh = round(h_norm * meta["crop_rect"]["height"] * float(meta["dpi_scale"]))
            except Exception:
                sx, sy, sw, sh = round(x * 1280), round(y * 720), round(w_norm * 1280), round(h_norm * 720)

        rec = container.overlay.show_annotation(kind, sx, sy, label=label, width=sw, height=sh)
        return {"ok": True, "annotation": rec, "norm": {"x": x, "y": y, "w": w_norm, "h": h_norm, "kind": kind, "label": label}}

    if name == "desktop_act":
        target_elevated = False
        win_focused = True
        if hwnd != "practice://window" and sys.platform == "win32":
            try:
                import ctypes
                from app.desktop.capture import is_hwnd_elevated

                target_elevated = bool(is_hwnd_elevated(int(hwnd)))
                fg = int(ctypes.windll.user32.GetForegroundWindow())
                win_focused = fg == int(hwnd)
            except Exception:
                target_elevated = False
                win_focused = False
        verdict = verify_desktop_action(
            args,
            mode=mode,
            target_is_elevated=target_elevated,
            window_focused=win_focused,
            rust_binary=container.desktop.rust_policy_bin,
        )
        if not verdict["allowed"]:
            return {"allowed": False, "reason": verdict["reason"], "blocked_rule": verdict["blocked_rule"]}

        # Step-Approve mode and sensitive actions in Co-Pilot mode return pending confirmation
        if verdict["requires_confirmation"]:
            with Session(container.engine) as session:
                approval = container.approvals.enqueue(
                    session=session,
                    action_type="desktop_act",
                    target_platform="browser",
                    target_account=hwnd,
                    summary=f"{args.get('action')} → {args.get('target')}",
                    payload={**redact_dict(args), "requires_live_desktop_confirm": True},
                    source_refs=["live:gemini-4-live"],
                )
            return {
                "allowed": True,
                "status": "awaiting_user_approval",
                "approval_id": approval.id,
                "reason": "Action queued for explicit user confirmation.",
            }

        # Execute low-risk action in Practice Window or Co-Pilot live mode
        if hwnd == "practice://window":
            container.desktop._execute_practice_action(args)
            return {"allowed": True, "status": "executed_practice", "practice_state": container.desktop.practice_state}

        if not container.desktop.live_input_enabled or container.desktop.emergency_stopped:
            return {"allowed": False, "reason": "OS Input is disabled or stopped. Enable OS Input first."}

        _, meta = capture_window_jpeg(hwnd)
        expected = int(hwnd) if hwnd.isdigit() else None
        kind = args["action"]
        if kind in {"click", "double_click", "right_click"}:
            pt = transform_crop_to_screen(float(args["x"]), float(args["y"]), meta["crop_rect"], tuple(meta["monitor_origin"]), float(meta["dpi_scale"]))
            container.overlay.show_annotation("pointer", pt["x"], pt["y"], label=str(args.get("target", "")), ttl_ms=1200)
            if kind == "click":
                send_left_click(pt["x"], pt["y"], expected_hwnd=expected, guard=container.takeover)
            elif kind == "double_click":
                send_double_click(pt["x"], pt["y"], expected_hwnd=expected, guard=container.takeover)
            else:
                send_right_click(pt["x"], pt["y"], expected_hwnd=expected, guard=container.takeover)
        elif kind == "drag":
            p1 = transform_crop_to_screen(float(args["x"]), float(args["y"]), meta["crop_rect"], tuple(meta["monitor_origin"]), float(meta["dpi_scale"]))
            p2 = transform_crop_to_screen(float(args["to_x"]), float(args["to_y"]), meta["crop_rect"], tuple(meta["monitor_origin"]), float(meta["dpi_scale"]))
            send_drag(p1["x"], p1["y"], p2["x"], p2["y"], expected_hwnd=expected, should_abort=lambda: container.desktop.emergency_stopped, guard=container.takeover)
        elif kind == "type_text":
            send_unicode_text(str(args.get("text", "")), expected_hwnd=expected, should_abort=lambda: container.desktop.emergency_stopped)
        elif kind == "scroll":
            send_scroll(int(args.get("delta", 0)), expected_hwnd=expected)
        elif kind == "hotkey":
            send_hotkey(list(args.get("keys") or []), expected_hwnd=expected)
        return {"allowed": True, "status": "executed_live", "action": kind}

    if name == "nexus_account_read":
        platform = str(args.get("platform", "")).lower().strip()
        account_id = str(args.get("account_id") or platform)
        resource = str(args.get("resource") or "credentials_meta")
        if resource == "credentials_meta":
            return redact_dict({"account_id": account_id, "meta": container.secrets.get_credentials_meta(account_id)})
        if container.secrets.is_frozen():
            return {"error": "Vault is frozen (Panic Revoke active)."}
        conn = container.connectors.get(platform)
        return redact_dict(conn.read(resource, account_id=account_id))

    if name == "nexus_propose_action":
        with Session(container.engine) as session:
            item = container.approvals.enqueue(
                session=session,
                action_type=str(args.get("action_type", "draft")),
                target_platform=str(args.get("platform", "general")),
                summary=str(args.get("summary", "")),
                payload=redact_dict(dict(args.get("payload") or {})),
                source_refs=["live:gemini-4-live"],
            )
            return {"approval_id": item.id, "status": item.status, "risk_tier": item.risk_tier}

    return {"error": f"Unknown live tool: {name}"}
