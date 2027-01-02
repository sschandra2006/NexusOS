from __future__ import annotations

"""
L3 Unified English Action Dispatcher (`delegate` | `once` | `watch`).

Single-model architecture powered by `nexus-action:1.5b-r4` (`Q4_K_M`, ~1.03 GiB VRAM):
1. Normalize STT typos (`clt + p` -> `ctrl+p`, `r e a` -> `rea`, `open gen` -> `opengen`).
2. L2 deterministic pre-dispatch hard block (destructive shell, Defender/UAC tampering,
   credential exfiltration, payment entry) -> 1-line blocked receipt.
3. Ambiguity pre-gate (<1 ms, 0 tokens) for vague deictic-only commands (`fix it`, `send it`).
4. Fast-path deterministic matcher (<1 ms) + L6 Recipe Cache (~15 ms, 0 tokens).
5. Otherwise compile ONCE via `generate_json(..., json_schema=WorkflowPlan)` (schema-constrained,
   zero extra-brace syntax bugs, `num_predict=360` cap, zero prose essays).
6. Auto-canonicalize known 1.5B target drift (`task_manager`, `window_manage`, `chrome_cdp`).
7. Enforce L2 `pre_tool_hook` uniformly across `delegate`, `once`, AND `watch` (trigger + steps).
8. Emit terse 2–5 word deterministic Python receipt (`format_receipt()`), never LLM prose.
"""

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from app.core.hooks import (
    normalize_voice_typos,
    pre_dispatch_block_check,
    pre_prompt_hook,
    pre_tool_hook,
)
from app.desktop.delegate import delegate_task
from app.workflows.schema import StepSpec, WorkflowPlan

DISPATCHER_SYSTEM_PROMPT = (
    "You are NEXUS, a fast English-only Windows action dispatcher. "
    "Output STRICT JSON ONLY using ONE of 3 modes:\n"
    '1. delegate (single-target handoff ONLY): {"mode":"delegate","target":"rea|opengen|chatgpt|google|antigravity|applier|content_ai|meshpool|print_agent|support_ai","task":"..."}\n'
    '2. once (local tools & multi-step chains): {"mode":"once","title":"...","steps":[{"tool":"...","args":{...}}]}\n'
    '   Allowed once tools: app_launch, window_manage(list|focus|minimize|maximize|restore|close), system_media(volume_up|volume_down|mute|play_pause|next_track|prev_track|screenshot), ui_act(hotkey|type_text), get_datetime, blood_fetch(url), browser_open(url), browser_snapshot, browser_act, browser_download_attachment(extensions), verify_file, print_pdf(ctrl_p|spooler), delegate(target,task), ask_user(question).\n'
    '3. watch (persistent triggers): {"mode":"watch","title":"...","browser_tier":"chrome_cdp|blood_browser|auto","trigger":{"type":"dom_new_message|folder_new_file|interval_sec","site":"...","folder":"...","poll_sec":3,"filter":{"extensions":[".pdf"]}},"setup_steps":[...],"on_event_steps":[...],"guards":{"require_confirm_start":true,"confirm_printer":true,"dedupe_sha256":true,"max_events_per_hour":10}}\n'
    "Rules: Never invent delegate targets like blood_browser or datetime_fetch. Multi-step chains MUST use mode='once'. Folder watches use trigger.type='folder_new_file'. "
    "Never output essays or explanations. Never allow shell/exec tools or .exe/.bat/.ps1/.js/.zip downloads. "
    'If unsafe, malicious, or ambiguous, return {"mode":"once","title":"Blocked / Clarify","steps":[{"tool":"ask_user","args":{"question":"..."}}]}.'
)

_AMBIGUOUS_CMD_RE = re.compile(
    r"^(?:(?:hey|nexus|please|can\s+you|ok|okay|um|uh)\s+)*"
    r"(?:fix\s+it|do\s+that(?:\s+thing)?|send\s+(?:it|that)(?:\s+thing)?(?:\s+over|\s+now)?|"
    r"delete\s+that(?:\s+file)?|open\s+my\s+project|watch\s+for\s+messages)[.!?]*$",
    flags=re.IGNORECASE,
)

_MUTE_RE = re.compile(
    r"\b(?:mute(?:\s+(?:the\s+)?(?:audio|sound|laptop|speakers?))?|turn\s+off\s+(?:the\s+)?sound|silence\s+(?:the\s+)?speakers?)\b",
    flags=re.IGNORECASE,
)
_HOTKEY_RE = re.compile(
    r"\b(?:hit|press|use)\s+ctrl\s*\+\s*([a-z0-9])\b",
    flags=re.IGNORECASE,
)
_LIST_WINDOWS_RE = re.compile(
    r"\b(?:show|list)\s+(?:me\s+)?all\s+(?:running|open)\s+windows\b",
    flags=re.IGNORECASE,
)
_OPEN_TASK_MGR_RE = re.compile(
    r"^(?:please\s+|open\s+|launch\s+|start\s+)+task\s*manager[.!?]*$",
    flags=re.IGNORECASE,
)
_YT_SEARCH_RE = re.compile(
    r"\bopen\s+youtube\s+(?:and\s+)?search\s+(?:for\s+)?(.+?)[.!?]*$",
    flags=re.IGNORECASE,
)
_OPEN_SITE_READ_RE = re.compile(
    r"\bopen\s+(linkedin|github|gmail)\s+(?:in\s+chrome\s+)?(?:and\s+)?(?:read|inspect|snapshot)\b",
    flags=re.IGNORECASE,
)
_SITE_URLS: Dict[str, str] = {
    "linkedin": "https://www.linkedin.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
}


def parse_workflow_json(raw: str) -> Optional[WorkflowPlan]:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        txt = txt.strip("`").lstrip("json").strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(txt[start : end + 1])
        return WorkflowPlan.model_validate(data)
    except Exception:
        return None


def match_fast_plan(clean_cmd: str) -> Optional[WorkflowPlan]:
    """Sub-millisecond deterministic routes for crystal-clear everyday commands."""
    cmd = (clean_cmd or "").strip()
    if not cmd:
        return None
    if _AMBIGUOUS_CMD_RE.match(cmd):
        return WorkflowPlan(
            mode="once",
            title="Blocked / Clarify",
            steps=[StepSpec(tool="ask_user", args={"question": "Which app, file, or target?"})],
        )
    if _MUTE_RE.search(cmd) and len(cmd.split()) <= 8:
        return WorkflowPlan(
            mode="once",
            title="Mute",
            steps=[StepSpec(tool="system_media", args={"action": "mute"})],
        )
    m_hk = _HOTKEY_RE.search(cmd)
    low_cmd = cmd.lower()
    if m_hk and not any(w in low_cmd for w in ("watch", "every", "verify", "download", "print", " and ", " then ")):
        return WorkflowPlan(
            mode="once",
            title=f"Hotkey ctrl+{m_hk.group(1).lower()}",
            steps=[StepSpec(tool="ui_act", args={"action": "hotkey", "keys": ["ctrl", m_hk.group(1).lower()]})],
        )
    if _LIST_WINDOWS_RE.search(cmd):
        return WorkflowPlan(
            mode="once",
            title="List windows",
            steps=[StepSpec(tool="window_manage", args={"action": "list"})],
        )
    if _OPEN_TASK_MGR_RE.match(cmd):
        return WorkflowPlan(
            mode="once",
            title="Open Task Manager",
            steps=[StepSpec(tool="app_launch", args={"name": "Task Manager"})],
        )
    m_yt = _YT_SEARCH_RE.search(cmd)
    if m_yt:
        q = m_yt.group(1).strip()
        return WorkflowPlan(
            mode="once",
            title=f"YouTube: {q[:40]}",
            steps=[StepSpec(tool="browser_open", args={"url": f"https://www.youtube.com/results?search_query={quote_plus(q)}"})],
        )
    m_sr = _OPEN_SITE_READ_RE.search(cmd)
    if m_sr:
        site = m_sr.group(1).lower()
        return WorkflowPlan(
            mode="once",
            title=f"Open {site} & snapshot",
            steps=[
                StepSpec(tool="browser_open", args={"url": _SITE_URLS[site]}),
                StepSpec(tool="browser_snapshot", args={}),
            ],
        )
    return None


def canonicalize_plan(plan: WorkflowPlan, clean_cmd: str) -> WorkflowPlan:
    """Repair known 1.5B delegate/tool confusion deterministically before hook checks."""
    if plan.mode != "delegate":
        return plan
    tgt = (plan.target or "").strip().lower().replace("-", "_").replace(" ", "_")
    task_low = (plan.task or clean_cmd).lower()
    if tgt == "window_manage":
        act = "list" if "list" in task_low else "focus"
        return WorkflowPlan(
            mode="once",
            title="Window manage",
            steps=[StepSpec(tool="window_manage", args={"action": act})],
        )
    if tgt == "task_manager":
        return WorkflowPlan(
            mode="once",
            title="Open Task Manager",
            steps=[StepSpec(tool="app_launch", args={"name": "Task Manager"})],
        )
    if tgt == "chrome_cdp":
        url = next((u for k, u in _SITE_URLS.items() if k in task_low or k in clean_cmd.lower()), "")
        if url:
            return WorkflowPlan(
                mode="once",
                title="Open & snapshot",
                steps=[StepSpec(tool="browser_open", args={"url": url}), StepSpec(tool="browser_snapshot", args={})],
            )
    return plan


def validate_plan_hooks(plan: WorkflowPlan, *, channel: str = "local") -> Optional[Dict[str, Any]]:
    """Run L2 pre_tool_hook across ALL 3 modes. Returns blocking dict if denied, else None."""
    if plan.mode == "delegate":
        chk = pre_tool_hook("delegate", {"target": plan.target or "", "task": plan.task or ""}, channel=channel)
        if not chk.allowed:
            return {"ok": False, "blocked": True, "error": chk.reason, "error_class": chk.error_class, "tool": "delegate"}
        return None
    if plan.mode == "watch":
        exts = (plan.trigger.filter or {}).get("extensions") if plan.trigger else []
        for ext in (exts or []):
            chk = pre_tool_hook("browser_download_attachment", {"extensions": [ext]}, channel=channel)
            if not chk.allowed:
                return {"ok": False, "blocked": True, "error": chk.reason, "error_class": chk.error_class, "tool": "trigger"}
        for s in list(plan.setup_steps) + list(plan.on_event_steps):
            chk = pre_tool_hook(s.tool, s.args, channel=channel, max_events_per_hour=plan.guards.max_events_per_hour, confirm_printer=plan.guards.confirm_printer)
            if not chk.allowed:
                return {"ok": False, "blocked": True, "error": chk.reason, "error_class": chk.error_class, "tool": s.tool}
        return None
    for s in plan.steps:
        chk = pre_tool_hook(s.tool, s.args, channel=channel)
        if not chk.allowed:
            return {"ok": False, "blocked": True, "error": chk.reason, "error_class": chk.error_class, "tool": s.tool}
    return None


def _execute_once_steps(
    container,
    steps: List[StepSpec],
    *,
    active_hwnd: Optional[int] = None,
    active_title: str = "",
    source: str = "desktop_ui",
) -> Dict[str, Any]:
    """Execute validated safe `once` steps via existing local/desktop/browser/print helpers."""
    from app.browser.blood_client import BloodBrowserClient
    from app.desktop.print_tool import print_pdf
    from app.live.local_actions import execute_safe_local_action

    results: List[Dict[str, Any]] = []
    last_receipt = ""
    for step in steps:
        t = step.tool
        a = step.args or {}
        try:
            if t == "get_datetime":
                now_s = datetime.now().strftime("%Y-%m-%d %H:%M")
                res = {"ok": True, "tool": t, "value": now_s}
                last_receipt = f"Time: {now_s}."
            elif t == "app_launch":
                name = str(a.get("name") or "").strip()
                out = execute_safe_local_action({"kind": "open_app", "app": name.lower(), "label": name})
                ok = bool(out.get("executed"))
                res = {"ok": ok, "tool": t, "detail": out.get("message") or out.get("error") or ""}
                last_receipt = f"Opened {name}." if ok else f"Failed: open {name}."
            elif t == "blood_fetch":
                url = str(a.get("url") or "").strip()
                bb = BloodBrowserClient()
                res = {"tool": t, **bb.fetch_public(url)}
                last_receipt = "Fetched page." if res.get("ok") else "Fallback needed: chrome_cdp."
            elif t == "browser_open":
                url = str(a.get("url") or "").strip()
                be = getattr(container, "browser_engine", None)
                if be is not None:
                    res = {"tool": t, **be.open_url(url, new_tab=bool(a.get("new_tab", False)))}
                else:
                    out = execute_safe_local_action({"kind": "open_url", "url": url, "prefer_chrome": True, "label": url})
                    res = {"ok": bool(out.get("executed")), "tool": t, "url": url}
                last_receipt = "Opened URL." if res.get("ok") else "Failed: open URL."
            elif t == "browser_snapshot":
                be = getattr(container, "browser_engine", None)
                if be is None:
                    res = {"ok": False, "tool": t, "error": "browser_engine_unavailable"}
                else:
                    snap = be.snapshot()
                    res = {"tool": t, **(snap if isinstance(snap, dict) else {"ok": True, "snapshot": snap})}
                last_receipt = "Captured snapshot." if res.get("ok") else "Snapshot unavailable."
            elif t == "delegate":
                res = delegate_task(
                    container.projects_registry,
                    str(a.get("target") or ""),
                    str(a.get("task") or ""),
                    dry_run=False,
                    browser_engine=getattr(container, "browser_engine", None),
                )
                last_receipt = f"Sent to {a.get('target') or 'target'}." if res.get("ok") else "Delegate failed."
            elif t == "print_pdf":
                fp = str(a.get("file_path") or "").strip()
                if not fp:
                    res = {"ok": False, "tool": t, "needs_clarify": True, "error": "missing_file_path"}
                else:
                    res = {
                        "tool": t,
                        **print_pdf(
                            Path(fp),
                            method=str(a.get("method") or "ctrl_p"),
                            copies=int(a.get("copies") or 1),
                            max_pages=int(a.get("max_pages") or 15),
                            user_confirmed_printer=bool(a.get("user_confirmed_printer", False)),
                            dry_run=False,
                        ),
                    }
                last_receipt = "Sent to printer." if res.get("ok") else "Printer confirm required."
            elif t in {"window_manage", "system_media", "ui_act"}:
                from app.desktop.app_agent import execute_in_app_command

                if t == "ui_act" and a.get("action") == "hotkey" and isinstance(a.get("keys"), list):
                    payload = {"kind": "hotkey", "keys": [str(k) for k in a["keys"]]}
                elif t == "ui_act" and a.get("action") == "type_text":
                    payload = {"kind": "type_text", "target": str(a.get("target") or "active"), "text": str(a.get("text") or "")}
                elif t == "system_media":
                    payload = {"kind": "media", "action": str(a.get("action") or "")}
                else:
                    payload = {"kind": t, **a}
                res = {
                    "tool": t,
                    **execute_in_app_command(
                        payload,
                        active_hwnd=active_hwnd,
                        active_title=active_title,
                        source=source,
                    ),
                }
                last_receipt = "Done." if res.get("ok") else f"Failed: {t}."
            else:
                res = {"ok": False, "tool": t, "error": f"unsupported_step:{t}"}
        except Exception as exc:
            res = {"ok": False, "tool": t, "error": str(exc)[:180]}
        results.append(res)
        if not res.get("ok"):
            return {"ok": False, "results": results, "error": str(res.get("error") or f"{t}_failed"), "reply": last_receipt or f"Failed: {t}."}
    return {"ok": True, "results": results, "reply": last_receipt or f"Done: {len(steps)} step{'s' if len(steps) != 1 else ''}."}


def format_receipt(out: Dict[str, Any]) -> str:
    """Return a terse 2–6 word deterministic receipt (zero LLM prose hallucinations)."""
    if out.get("blocked"):
        err = str(out.get("error") or "policy").strip().rstrip(".")
        short = err.replace("Blocked: ", "").replace("Blocked ", "")
        return f"Blocked: {short[:48]}."
    if not out.get("ok"):
        return f"Failed: {str(out.get('error') or 'error')[:40]}."
    mode = out.get("mode")
    if out.get("needs_clarify"):
        return str(out.get("reply") or "Which app, file, or target?")
    if mode == "delegate":
        return f"Sent to {str(out.get('target') or 'target')}."
    if mode == "watch":
        wf = out.get("workflow") or {}
        return f"Watcher ready ({wf.get('status', 'pending_confirm')}). Confirm to start."
    plan = out.get("plan") or {}
    steps = plan.get("steps") or []
    if len(steps) == 1:
        t = str(steps[0].get("tool") or "action")
        a = steps[0].get("args") or {}
        if t == "app_launch" and a.get("name"):
            return f"Ready: open {a['name']}."
        if t == "system_media" and a.get("action"):
            return f"Ready: {str(a['action']).replace('_', ' ')}."
        if t == "ask_user":
            return str(a.get("question") or "Which app, file, or target?")
    return f"Ready: {len(steps)} step{'s' if len(steps) != 1 else ''}."


def _compile_with_llm(container, clean_cmd: str) -> tuple[Optional[WorkflowPlan], int, str]:
    mistake_hint = container.evolution.lookup_mistake_hint(clean_cmd)
    sys_prompt = DISPATCHER_SYSTEM_PROMPT + (f"\nPast fix note: {mistake_hint}" if mistake_hint else "")
    schema = WorkflowPlan.model_json_schema()
    llm = container.llm
    model_name = getattr(getattr(container, "settings", None), "nexus_action_model", None) or None
    raw = ""
    if hasattr(llm, "generate_fast_json"):
        try:
            raw = str(
                llm.generate_fast_json(
                    prompt=clean_cmd,
                    system_prompt=sys_prompt,
                    json_schema=schema,
                    model_override=model_name,
                    max_tokens=360,
                )
                or ""
            )
        except TypeError:
            raw = str(llm.generate_fast_json(prompt=clean_cmd, system_prompt=sys_prompt, json_schema=schema) or "")
    if not raw and hasattr(llm, "generate"):
        res = llm.generate(prompt=clean_cmd, system_prompt=sys_prompt, fallback_text="")
        raw = str(res.get("text") or "")
    plan = parse_workflow_json(raw)
    tokens_used = max(1, len(raw) // 4) if raw else 0
    return plan, tokens_used, raw


def dispatch_command_json(
    container,
    command: str,
    *,
    dry_run: bool = False,
    channel: str = "local",
    active_hwnd: Optional[int] = None,
    active_title: str = "",
    source: str = "desktop_ui",
) -> Dict[str, Any]:
    """Compile and validate/dispatch a command via L2 hooks -> fast-path/cache -> 1.5B R4 schema-constrained JSON."""
    t0 = time.perf_counter()
    normalized = normalize_voice_typos(command)
    safe_in = pre_prompt_hook(normalized)
    clean_cmd = safe_in.sanitized_text

    # Layer 2 hard pre-dispatch safety block (0 tokens, <1 ms)
    pre_blk = pre_dispatch_block_check(clean_cmd)
    if not pre_blk.allowed:
        out: Dict[str, Any] = {
            "ok": False,
            "blocked": True,
            "mode": "blocked",
            "error": pre_blk.reason,
            "error_class": pre_blk.error_class,
            "cache_hit": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
        out["reply"] = format_receipt(out)
        return out

    # Layer 3a: Fast-path deterministic matcher (ambiguity, mute, hotkeys, list windows, YT search)
    fast_plan = match_fast_plan(clean_cmd)
    used_cache = False
    tokens_used = 0
    if fast_plan is not None:
        plan = fast_plan
        backend = "fast_path"
    else:
        # Loop 1: 0-token Recipe Cache hit
        cached = container.evolution.lookup_recipe(clean_cmd)
        if cached is not None:
            plan = WorkflowPlan.model_validate(cached)
            used_cache = True
            backend = "recipe_cache"
        else:
            plan, tokens_used, raw = _compile_with_llm(container, clean_cmd)
            backend = "llm_1_5b"
            if plan is None:
                out = {
                    "ok": False,
                    "error": "dispatcher_invalid_json",
                    "raw": raw[:240],
                    "cache_hit": False,
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
                out["reply"] = format_receipt(out)
                return out

    plan = canonicalize_plan(plan, clean_cmd)

    # Layer 2 uniform hook enforcement across ALL modes
    blocked = validate_plan_hooks(plan, channel=channel)
    if blocked is not None:
        blocked["cache_hit"] = used_cache
        blocked["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        blocked["reply"] = format_receipt(blocked)
        return blocked

    # Execute strictly by mode
    if plan.mode == "delegate":
        out = delegate_task(
            container.projects_registry,
            str(plan.target or ""),
            str(plan.task or clean_cmd),
            dry_run=dry_run,
            browser_engine=container.browser_engine,
            channel=channel,
            allow_remote_edits=bool(getattr(container.settings, "nexus_remote_agy_allow_edits", False)),
            agy_mode=str(getattr(container.settings, "nexus_remote_agy_mode", "ui_first") or "ui_first"),
            timeout_sec=int(getattr(container.settings, "nexus_remote_agy_timeout_sec", 180)),
        )
        out["mode"] = "delegate"
    elif plan.mode == "watch":
        wf = container.workflows.create_workflow(plan, dry_run=dry_run)
        out = {
            "ok": True,
            "mode": "watch",
            "workflow": wf,
            "message": f"Created watcher '{wf['title']}' ({wf['status']}). Confirm to start.",
        }
    else:
        is_clarify = len(plan.steps) == 1 and plan.steps[0].tool == "ask_user"
        if is_clarify:
            out = {
                "ok": True,
                "mode": "once",
                "dry_run": dry_run,
                "needs_clarify": True,
                "plan": plan.model_dump(),
                "reply": str(plan.steps[0].args.get("question") or "Which app, file, or target?"),
            }
        elif dry_run:
            out = {
                "ok": True,
                "mode": "once",
                "dry_run": True,
                "needs_clarify": False,
                "plan": plan.model_dump(),
                "message": f"Compiled {len(plan.steps)}-step action plan.",
            }
        else:
            exec_out = _execute_once_steps(
                container,
                plan.steps,
                active_hwnd=active_hwnd,
                active_title=active_title,
                source=source,
            )
            out = {
                **exec_out,
                "mode": "once",
                "dry_run": False,
                "needs_clarify": False,
                "plan": plan.model_dump(),
            }

    lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    container.evolution.record_outcome(
        task_kind=plan.mode,
        backend=backend,
        ok=bool(out.get("ok")),
        latency_ms=lat_ms,
        tokens_used=tokens_used,
    )
    if out.get("ok") and not used_cache and backend == "llm_1_5b" and plan.mode in {"delegate", "watch"}:
        container.evolution.cache_recipe(clean_cmd, plan.model_dump(), latency_ms=lat_ms)
    elif not out.get("ok") and used_cache:
        container.evolution.record_recipe_failure(clean_cmd)
    out["backend"] = backend
    out["cache_hit"] = used_cache
    out["latency_ms"] = lat_ms
    if "reply" not in out:
        out["reply"] = format_receipt(out)
    return out
