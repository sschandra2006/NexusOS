from __future__ import annotations

"""
Unified CommandOrchestrator for NEXUS (shared across Desktop UI, Floating Mic,
Mobile LAN, and Cloud Relay).

Execution tiers:
1. Instant Control Gate (<5 ms): stop / cancel / abort + hard safety blocks.
2. Fast Deterministic Actions (<50 ms): native in-app commands, bare opens,
   explicit YouTube/Google searches, and exact hotkeys.
3. Step-Graph / Agent Tool-Calling Loop (wired in Phase 3): general multi-step
   web + desktop execution over BrowserEngine (ARIA snapshot) & DesktopUIEngine (UIA tree).
4. System 2 Chat/Draft (single fast think=False pass) with attention-pruned context.
"""

import re
import time
from typing import Any, Dict, List, Optional, Tuple

_WINDOW_REF_RE = re.compile(
    r"\b(this|these|here|above|below|selected|highlighted|current(?:ly)?|active|screen|window|page|tab|my\s+app)\b",
    flags=re.IGNORECASE,
)


_BROWSER_TITLE_TOKENS = ("chrome", "edge", "firefox", "comet")
_BROWSER_READ_RE = re.compile(
    r"\b(?:read\s+(?:this|the\s+first|the\s+top)|summarize\s+(?:this|the)|what\s+does\s+this\s+page|"
    r"extract\s+(?:all\s+links|the\s+table)|list\s+headings|explain\s+this\s+error\s+on\s+screen|"
    r"translate\s+this\s+page|copy\s+the\s+code\s+block|what\s+is\s+the\s+price\s+shown)\b",
    flags=re.IGNORECASE,
)
_BROWSER_ACT_RE = re.compile(
    r"\b(?:select|dismiss|tap|toggle|check|uncheck|checkbox|sort|filter|fill|search\s+inside|search\s+this\s+repo|"
    r"comment\s+saying|put\s+.+\s+in\s+the\s+filter|insert\s+.+\s+into\s+the\s+description|"
    r"clear\s+the\s+search|turn\s+(?:on|off)\s+(?:captions|subtitles)|subtitles?\s+(?:on|off)|"
    r"theater\s+mode|mini\s*player|speed\s+up|slow\s+down|loop\s+this\s+video|"
    r"duplicate\s+tab|pin\s+this\s+tab|hard\s+reload|bookmark\s+this|zoom\s+(?:in|out)|reset\s+zoom)\b",
    flags=re.IGNORECASE,
)
_SAFE_CHAT_GUARD_RE = re.compile(
    r"^(?:(?:um+|uh+|erm+|er+|well|hey|hi|hello|nexus|please|can\s+you|could\s+you|ok|okay)\b[\s,!.:-]*)*"
    r"(?:explain|what\s+(?:is|are|does|do)|why\s+(?:is|are|does|do|did)|who\s+invented|"
    r"how\s+(?:do\s+i|to|does)|compare|write\s+(?:a|an)\s+(?:email|reply|essay|story|poem|letter|summary|function|script)|"
    r"draft\s+(?:a|an)|translate|list\s+\d+)\b",
    flags=re.IGNORECASE,
)


_UNADDRESSABLE_FRAGMENT_RE = re.compile(
    r"^(?:"
    r"don't have no(?:\.{2,}|$)|"
    r"to have a video$|"
    r"when that phone have website$|"
    r"(?:and|or|but|so|then|with|the|a|an|my|your|this|that)\.{2,}$|"
    r"\.{2,}"
    r")$",
    flags=re.IGNORECASE,
)


def is_unaddressable_fragment(command: str) -> bool:
    """
    DeskDive-inspired AddressabilityVerdict pre-check for trailing/garbled ambient
    mic fragments (returns True only for clearly truncated non-commands).
    """
    txt = (command or "").strip()
    if not txt:
        return True
    if _UNADDRESSABLE_FRAGMENT_RE.fullmatch(txt):
        return True
    # Trailing ellipsis on a very short fragment (e.g., "Don't have no...")
    words = re.findall(r"[a-zA-Z']+", txt)
    if txt.endswith("...") and len(words) <= 4:
        return True
    return False


def _references_active_window(cmd: str) -> bool:
    """Return True only when the command deictically refers to the user's current window/screen."""
    return bool(_WINDOW_REF_RE.search(cmd or ""))

from app.decision.attention import prune_context_for_system2
from app.graph.planner import is_multistep_browser_command
from app.live.local_actions import (
    classify_action_with_ollama,
    execute_safe_local_action,
    parse_safe_local_action,
)
from app.memory.global_task_seeds import match_global_task_seed
from app.voice.stt import clean_dictation_text


class CommandOrchestrator:
    def __init__(self, container) -> None:
        self.container = container

    def _load_system2_context(self, cmd: str) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        profile = self.container.vault.read_json("profile/profile.json", {})
        skills = self.container.vault.read_json("profile/skills.json", [])
        similar_cached = self.container.task_cache.lookup_similar(cmd, top_k=2)
        cache_ref = similar_cached[0] if similar_cached else None
        context_spans: List[Dict[str, Any]] = [
            {
                "label": "profile",
                "text": f"Owner: {profile.get('full_name') or 'Owner'}. Summary: {str(profile.get('summary') or '')[:300]}",
                "priority": 0.4,
            },
            {
                "label": "skills",
                "text": "Skills: " + ", ".join(str(s.get("name", "")) for s in skills[:15] if s.get("name")),
                "priority": 0.1,
            },
        ]
        for idx, c_item in enumerate(similar_cached):
            context_spans.append(
                {
                    "label": f"past_task_{idx + 1}",
                    "text": f"Past succeeded task: '{c_item.get('command')}' via {c_item.get('provider')} -> {c_item.get('reply', '')[:160]}",
                    "priority": 0.5,
                }
            )
        # Inject compact top-2 local RAG playbooks (pure TF-IDF, 0 MB extra VRAM) to reduce prompt tokens.
        vectors = getattr(self.container, "vectors", None)
        if vectors is not None:
            try:
                for idx, hit in enumerate(vectors.search(cmd, top_k=2)):
                    if float(hit.get("score") or 0.0) <= 0.0:
                        continue
                    context_spans.append(
                        {
                            "label": f"rag_{idx + 1}",
                            "text": f"{hit.get('title', 'Note')}: {str(hit.get('text') or '')[:300]}",
                            "priority": 0.45,
                        }
                    )
            except Exception:
                pass
        return context_spans, cache_ref

    def handle(
        self,
        command: str,
        *,
        source: str = "desktop_ui",
        mode: str = "guide",
        active_hwnd: Optional[int] = None,
        active_title: str = "",
        allow_gui_actions: bool = True,
        allow_agent_loop: bool = True,
        stop_event=None,
    ) -> Dict[str, Any]:
        t_req = time.perf_counter()
        cmd = clean_dictation_text(command)
        if not cmd:
            return {
                "reply": "Command text is required.",
                "provider": "validation",
                "status": "failed",
                "route": "empty",
                "latency_ms": 0.0,
                "decision_trace": {},
            }

        def _done(
            reply: str,
            provider: str,
            status: str,
            route: str,
            trace: Dict[str, Any],
            **extra: Any,
        ) -> Dict[str, Any]:
            total_ms = round((time.perf_counter() - t_req) * 1000.0, 2)
            trace["total_latency_ms"] = total_ms
            return {
                "command": cmd,
                "reply": reply,
                "provider": provider,
                "status": status,
                "route": route,
                "latency_ms": total_ms,
                "decision_trace": trace,
                **extra,
            }

        # 1. Safety floor + instant stop/cancel control intent
        action = parse_safe_local_action(cmd)
        multistep_browser = is_multistep_browser_command(cmd)
        harness_res = self.container.decision.route_command(
            command=cmd,
            context_spans=None,
            has_deterministic_action=(action is not None and action.get("kind") != "blocked") or multistep_browser,
            source=source,
        )
        trace = dict(harness_res.trace)

        if harness_res.decision.route == "control_stop":
            self.container.graph.stop()
            self.container.desktop.emergency_stop(f"voice_stop:{source}")
            agent_loop = getattr(self.container, "agent_loop", None)
            if agent_loop is not None:
                agent_loop.stop()
            return _done("Stopped active task.", "control_stop", "completed", "control_stop", trace)

        if harness_res.final_route == "unsafe_block" or (action and action.get("kind") == "blocked"):
            msg = (action or {}).get("reason") or harness_res.decision.reason
            reply = f"Blocked by NEXUS safety policy: {msg}"
            self.container.vault.append_audit("local_action_blocked", {"reason": msg[:200], "route": harness_res.final_route})
            return _done(reply, "policy_gate", "blocked", harness_res.final_route, trace)

        # Enforce confirm risk tier for elevated/state-changing local launches (e.g., bare "open powershell")
        if harness_res.decision.risk_tier == "confirm" and action is not None and action.get("kind") in {"open_desktop_app", "open_app"}:
            reason = harness_res.decision.reason or "This action requires explicit user confirmation."
            reply = f"Confirmation required before executing: {reason}"
            self.container.vault.append_audit(
                "local_action_confirm_required",
                {"kind": action.get("kind"), "label": action.get("label", ""), "reason": reason[:200]},
            )
            return _done(reply, "policy_gate", "confirm_required", "confirm_gate", trace)

        # 1a. DeskDive-inspired Addressability gate: reject garbled trailing mic fragments quickly
        if source in {"desktop_mic", "voice"} and is_unaddressable_fragment(cmd):
            return _done(
                "I didn't catch a clear command — please repeat that.",
                "addressability_gate",
                "clarify",
                "addressability_gate",
                trace,
            )

        # 1b. Browser active-page read/summarize & interactive web actions (avoid hijacking into chat_draft or new Google search)
        title_low = (active_title or "").lower()
        is_browser_active = any(b in title_low for b in _BROWSER_TITLE_TOKENS)
        cmd_clean_low = cmd.lower()
        if allow_gui_actions and is_browser_active and _BROWSER_READ_RE.search(cmd_clean_low):
            agent_loop = getattr(self.container, "agent_loop", None)
            if allow_agent_loop and agent_loop is not None and getattr(self.container.settings, "nexus_agent_loop_enabled", False) and self.container.llm.active_provider() in {"ollama", "groq", "llamacpp", "meshpool"}:
                loop_res = agent_loop.run(command=cmd, active_hwnd=active_hwnd, active_title=active_title, mode=mode, stop_event=stop_event)
                if loop_res.get("status") != "skipped":
                    return _done(str(loop_res.get("reply") or "Done."), str(loop_res.get("provider") or "agent_loop"), str(loop_res.get("status") or "completed"), "agent_loop", trace, graph_run={"steps": loop_res.get("steps") or [], "status": loop_res.get("status"), "final_url": loop_res.get("final_url", "")})
            return _done("Browser page-read requires the agent loop with Chrome CDP attached.", "browser_read", "completed", "agent_loop", trace)

        # 1c. Pure informational / writing guard (never hijack "how do I open notepad" or "write an email about opening github")
        #     Allow explicit document/drawing/file creation intents targeting Word, Notepad, or Paint through!
        is_doc_or_draw_intent = bool(
            re.search(r"\b(?:in\s+word|open\s+word|in\s+notepad|open\s+notepad|open\s+paint|in\s+paint|draw\s+(?:a|an|the)?\s*\w+|prepare\s+a\s+document)\b", cmd_clean_low)
        )
        if _SAFE_CHAT_GUARD_RE.match(cmd) and "antigravity" not in cmd_clean_low and not is_doc_or_draw_intent:
            # Skip straight to System 2 chat_draft (step 10)
            action = None
            multistep_browser = False
            harness_res.final_route = "chat_draft"
            allow_gui_actions_for_turn = False
        else:
            allow_gui_actions_for_turn = allow_gui_actions

        # 1c-bis. Safe Allowlisted PDF / Document Finder & Send-to-Phone (remote channels only, 0 tokens)
        if source in {"mobile", "mobile_queue", "relay"} and getattr(self.container, "file_transfers", None) is not None:
            from app.mobile.file_finder import (
                default_share_roots,
                find_shareable_files,
                parse_find_send_request,
                prepare_file_handoff,
            )

            fs_req = parse_find_send_request(cmd)
            if fs_req is not None:
                sel_key = "relay" if source in {"mobile_queue", "relay"} else "mobile"
                if fs_req["kind"] == "select_index":
                    picked = self.container.file_transfers.pick_choice(sel_key, int(fs_req["index"]))
                    if picked is not None:
                        handoff = prepare_file_handoff(self.container, picked, source=source, skip_whatsapp=not allow_gui_actions and source == "mobile_queue")
                        return _done(
                            str(handoff.get("reply") or "Done."),
                            "file_finder",
                            "completed" if handoff.get("ok") else "failed",
                            "file_handoff",
                            trace,
                            attachment=handoff.get("attachment"),
                        )
                elif fs_req["kind"] == "find_send":
                    roots = default_share_roots(
                        self.container.vault.root,
                        extra_roots=str(getattr(self.container.settings, "nexus_mobile_share_roots", "") or ""),
                    )
                    hits = find_shareable_files(
                        list(fs_req.get("tokens") or []),
                        roots=roots,
                        vault_root=self.container.vault.root,
                        ext_filter=fs_req.get("ext_filter"),
                        limit=5,
                    )
                    if not hits:
                        ext_lbl = fs_req.get("ext_filter") or "shareable file"
                        return _done(
                            f"No matching {ext_lbl} found in Downloads, Documents, Desktop, or vault documents.",
                            "file_finder",
                            "completed",
                            "file_handoff",
                            trace,
                        )
                    if len(hits) == 1 or fs_req.get("latest_only"):
                        handoff = prepare_file_handoff(self.container, hits[0]["path"], source=source, skip_whatsapp=not allow_gui_actions and source == "mobile_queue")
                        return _done(
                            str(handoff.get("reply") or "Done."),
                            "file_finder",
                            "completed" if handoff.get("ok") else "failed",
                            "file_handoff",
                            trace,
                            attachment=handoff.get("attachment"),
                        )
                    self.container.file_transfers.save_choices(sel_key, [h["path"] for h in hits])
                    lines = [f"{idx + 1}. {h['filename']} ({h['size_label']})" for idx, h in enumerate(hits)]
                    return _done(
                        "Found multiple matches — reply `send #N`:\n" + "\n".join(lines),
                        "file_finder",
                        "clarify",
                        "file_handoff",
                        trace,
                    )

        # 2. Native in-app actions FIRST (deterministic <1s, avoids dispatcher double-execution & timeouts)
        if allow_gui_actions_for_turn or source in {"mobile", "mobile_queue", "relay"}:
            from app.desktop.app_agent import execute_in_app_command, parse_in_app_command

            in_app = parse_in_app_command(cmd, active_title=active_title)
            if in_app is not None and (allow_gui_actions_for_turn or in_app.get("kind") == "agy_task"):
                outcome = execute_in_app_command(
                    in_app,
                    active_hwnd=active_hwnd,
                    active_title=active_title,
                    llm=self.container.llm,
                    browser_engine=getattr(self.container, "browser_engine", None),
                    source=source,
                    registry=getattr(self.container, "projects_registry", None),
                    allow_remote_edits=bool(getattr(self.container.settings, "nexus_remote_agy_allow_edits", False)),
                    agy_mode=str(getattr(self.container.settings, "nexus_remote_agy_mode", "ui_first") or "ui_first"),
                    timeout_sec=int(getattr(self.container.settings, "nexus_remote_agy_timeout_sec", 180)),
                )
                sid = "agy_dispatch" if in_app.get("kind") == "agy_task" else "in_app_control"
                self.container.skills.record_outcome(
                    skill_id=sid,
                    command=cmd,
                    ok=bool(outcome.get("ok")),
                    failure_reason="" if outcome.get("ok") else str(outcome.get("message", "")),
                    route="in_app",
                )
                self.container.vault.append_audit(
                    "in_app_action_executed",
                    {"kind": in_app.get("kind"), "ok": outcome.get("ok", False)},
                )
                reply = str(outcome.get("message") or ("Done." if outcome.get("ok") else "In-app action failed."))
                prov = str(outcome.get("provider") or "app_agent")
                st = "completed" if outcome.get("ok") else "failed"
                return _done(reply, prov, st, "in_app", trace, action_result=outcome)

        # 2b. Feature-flagged L3 single-model action dispatcher (`nexus-action:1.5b-r5` + L2 guardrails)
        if (
            getattr(self.container.settings, "nexus_dispatcher_enabled", False)
            and harness_res.final_route != "chat_draft"
            and not multistep_browser
            and self.container.llm.active_provider() != "llamacpp"
        ):
            from app.core.dispatcher import dispatch_command_json

            disp = dispatch_command_json(
                self.container,
                cmd,
                dry_run=not allow_gui_actions_for_turn,
                channel="remote" if source in {"mobile", "mobile_queue", "relay"} else "local",
                active_hwnd=active_hwnd,
                active_title=active_title,
                source=source,
            )
            st = "blocked" if disp.get("blocked") else ("clarify" if disp.get("needs_clarify") else ("completed" if disp.get("ok") else "failed"))
            # Return immediately on success, block, OR executed action failure (never double-execute!)
            if disp.get("ok") or disp.get("blocked") or disp.get("error") != "dispatcher_invalid_json":
                return _done(
                    str(disp.get("reply") or "Done."),
                    str(disp.get("backend") or "dispatcher_r4"),
                    st,
                    str(disp.get("mode") or "dispatcher"),
                    trace,
                    action_result=disp,
                )

        # 3. Direct deterministic search URL for simple Chrome/Edge/Google searches (fast <50 ms)
        if allow_gui_actions_for_turn and action is not None and action.get("kind") == "open_url" and "google.com/search" in str(action.get("url", "")) and not (is_browser_active and "search inside" in cmd_clean_low):
            outcome = execute_safe_local_action(action)
            reply = str(outcome.get("message") or outcome.get("error") or "Opened search.")
            ok = bool(outcome.get("executed"))
            self.container.skills.record_outcome(
                skill_id="web_search",
                command=cmd,
                ok=ok,
                failure_reason="" if ok else reply,
                route="local_action",
            )
            if ok:
                self.container.task_cache.record_success(
                    command=cmd,
                    provider="local_action",
                    reply=reply,
                    skill_id="web_search",
                    final_url=str(outcome.get("url") or ""),
                )
            return _done(reply, "local_action" if ok else "policy_gate", "completed" if ok else "blocked", "local_action", trace, action_result=outcome)

        # 4. Multi-step browser / media Step-Graph recipes
        if allow_gui_actions_for_turn and multistep_browser:
            # Fast-clarify ambiguous YouTube/media requests BEFORE launching Playwright or AgentLoop!
            if re.search(r"\byoutube\b", cmd_clean_low) and re.search(r"\bplay\s+(?:a|any|some)\s+(?:song|video|music)\b", cmd_clean_low):
                return _done(
                    "Which song or artist would you like me to play on YouTube?",
                    "clarify",
                    "clarify",
                    "step_graph",
                    trace,
                )
            graph_res = self.container.graph.run_command(cmd, dry_run=False, source=source)
            if graph_res.get("status") != "unmatched":
                sid = str(graph_res.get("skill_id") or "youtube_play")
                self.container.skills.record_outcome(
                    skill_id=sid,
                    command=cmd,
                    ok=bool(graph_res.get("ok")),
                    failure_reason="" if graph_res.get("ok") else str(graph_res.get("message", "")),
                    route="step_graph",
                )
                reply = str(graph_res.get("message") or "Browser workflow finished.")
                if graph_res.get("ok"):
                    self.container.task_cache.record_success(
                        command=cmd,
                        provider="step_graph_playwright",
                        reply=reply,
                        skill_id=sid,
                        final_url=str(graph_res.get("final_url") or ""),
                        steps_summary=[str(s.get("label") or "") for s in (graph_res.get("steps") or [])],
                    )
                else:
                    self.container.task_cache.invalidate(cmd, reason=reply)
                return _done(
                    reply,
                    "step_graph_playwright",
                    "completed" if graph_res.get("ok") else "failed",
                    "step_graph",
                    trace,
                    graph_run=graph_res,
                )

        # 5. Deterministic local open (bare app/site/URL — only when NOT an unmatched multistep task)
        if allow_gui_actions_for_turn and action is not None and not (multistep_browser and action.get("kind") != "open_url"):
            if not multistep_browser or "search" in str(action.get("url", "")):
                outcome = execute_safe_local_action(action)
                sid = "open_desktop_app" if action.get("kind") in {"open_desktop_app", "open_app"} else "open_website"
                reply = str(outcome.get("message") or outcome.get("error") or "No local action executed.")
                ok = bool(outcome.get("executed"))
                self.container.skills.record_outcome(
                    skill_id=sid,
                    command=cmd,
                    ok=ok,
                    failure_reason="" if ok else str(outcome.get("error") or reply),
                    route="local_action",
                )
                if ok:
                    self.container.task_cache.record_success(
                        command=cmd,
                        provider="local_action",
                        reply=reply,
                        skill_id=sid,
                        final_url=str(outcome.get("url") or ""),
                    )
                self.container.vault.append_audit(
                    "local_action_executed",
                    {"kind": action.get("kind"), "label": action.get("label", ""), "executed": ok},
                )
                return _done(reply, "local_action" if ok else "policy_gate", "completed" if ok else "blocked", "local_action", trace, action_result=outcome)

        # 5b. Global Real-World Task Seed match (zero LLM tokens, < 10 ms) for phrased everyday commands
        if allow_gui_actions_for_turn and action is None and not multistep_browser:
            seed_hit = match_global_task_seed(cmd)
            if seed_hit is not None:
                outcome = execute_safe_local_action(seed_hit["action"])
                ok = bool(outcome.get("executed"))
                reply = str(outcome.get("message") or outcome.get("error") or "Done.")
                trace["seed_match"] = {"seed_id": seed_hit["seed_id"], "score": seed_hit["score"]}
                if ok:
                    self.container.task_cache.record_success(
                        command=cmd,
                        provider="local_action",
                        reply=reply,
                        skill_id=seed_hit["seed_id"],
                        final_url=str(outcome.get("url") or ""),
                    )
                return _done(reply, "local_action" if ok else "policy_gate", "completed" if ok else "blocked", "local_action", trace, action_result=outcome)

        # 6. General-purpose Tool-Calling Agent Loop (works on local Ollama or optional Groq free tier)
        agent_loop = getattr(self.container, "agent_loop", None)
        browser_needs_agent = allow_gui_actions_for_turn and is_browser_active and bool(_BROWSER_ACT_RE.search(cmd_clean_low))
        compound_office = allow_gui_actions_for_turn and bool(
            re.search(r"\bopen\s+(?:word|excel|powerpoint|notepad)\s+and\s+.+\s+and\s+save\b", cmd_clean_low)
        )
        if (
            allow_agent_loop
            and allow_gui_actions_for_turn
            and agent_loop is not None
            and getattr(self.container.settings, "nexus_agent_loop_enabled", False)
            and (multistep_browser or browser_needs_agent or compound_office or harness_res.final_route in {"local_action", "desktop_control"})
            and self.container.llm.active_provider() in {"ollama", "groq", "llamacpp", "meshpool"}
        ):
            loop_res = agent_loop.run(
                command=cmd,
                active_hwnd=active_hwnd,
                active_title=active_title,
                mode=mode,
                stop_event=stop_event,
            )
            if loop_res.get("status") != "skipped":
                st = str(loop_res.get("status") or "completed")
                reply = str(loop_res.get("reply") or "Done.")
                loop_prov = str(loop_res.get("provider") or "agent_loop")
                loop_steps = [str(s.get("label") or "") for s in (loop_res.get("steps") or [])]
                if loop_res.get("ok") and st == "completed" and loop_steps:
                    self.container.task_cache.record_success(
                        command=cmd,
                        provider=loop_prov,
                        reply=reply,
                        skill_id="agent_tool_loop",
                        steps_summary=loop_steps,
                    )
                return _done(
                    reply,
                    loop_prov,
                    st,
                    "agent_loop",
                    trace,
                    graph_run={"steps": loop_res.get("steps") or [], "status": st, "final_url": loop_res.get("final_url", "")},
                )

        # 7. Unmatched multistep command clarifies instead of opening bare Chrome
        if multistep_browser:
            reply = f"I heard '{cmd}', but couldn't determine what to search or open. Please repeat the site and search term clearly."
            return _done(reply, "clarify", "clarify", "step_graph", trace)

        # 8. Single-pass JSON action classifier fallback (for phrased local/desktop requests)
        if action is None and harness_res.final_route in {"local_action", "desktop_control"}:
            if not allow_gui_actions:
                return _done(
                    "UI control command queued — confirm directly on your PC Dashboard.",
                    "desktop_router",
                    "needs_desktop",
                    "desktop_control",
                    trace,
                )
            classified = classify_action_with_ollama(self.container.llm, cmd, active_title=active_title)
            if classified is not None:
                ckind = classified.get("kind")
                if ckind == "clarify":
                    reply = str(classified.get("message") or "Which app or project should I open?")
                    return _done(reply, "ollama_clarify", "clarify", harness_res.final_route, trace)
                if ckind in {"uia_click", "hotkey"}:
                    from app.desktop.app_agent import execute_in_app_command

                    outcome = execute_in_app_command(classified, active_hwnd=active_hwnd, active_title=active_title, source=source)
                    reply = str(outcome.get("message") or ("Done." if outcome.get("ok") else "In-app action failed."))
                    prov = str(outcome.get("provider") or "app_agent")
                    st = "completed" if outcome.get("ok") else "failed"
                    self.container.vault.append_audit("in_app_action_executed", {"kind": ckind, "ok": outcome.get("ok", False)})
                    return _done(reply, prov, st, "in_app", trace, action_result=outcome)
                outcome = execute_safe_local_action(classified)
                ok = bool(outcome.get("executed"))
                reply = str(outcome.get("message") or outcome.get("error") or "Done.")
                return _done(reply, "local_action" if ok else "policy_gate", "completed" if ok else "blocked", "local_action", trace, action_result=outcome)
            if harness_res.final_route == "local_action":
                reply = f"I heard '{cmd}', but didn't find a matching app or site. Try saying the exact app name or search query."
                return _done(reply, "ollama_clarify", "clarify", harness_res.final_route, trace)

        # 9. Desktop UI inspect fallback
        if harness_res.final_route == "desktop_control":
            if active_hwnd and allow_gui_actions:
                from app.desktop.app_agent import execute_in_app_command

                inspected = execute_in_app_command({"kind": "uia_inspect"}, active_hwnd=active_hwnd, active_title=active_title, source=source)
                if inspected.get("ok") and inspected.get("controls"):
                    reply = f"Couldn't match that UI step directly. {inspected.get('message')}"
                    return _done(reply, "pywinauto_uia", "completed", "desktop_control", trace, action_result=inspected)
            reply = "Say the exact control or app name (for example: 'open Notepad', 'click Save button', or 'in Antigravity run tests')."
            return _done(reply, "desktop_router", "completed", "desktop_control", trace)

        # 10. General Q&A / writing escalated to System 2 with attention-pruned context
        # Check exact TaskCache hit only for deterministic safe local actions (never stale failed chats).
        exact_hit = self.container.task_cache.lookup_exact(cmd)
        if exact_hit and exact_hit.get("provider") == "local_action" and exact_hit.get("final_url") and allow_gui_actions:
            outcome = execute_safe_local_action({"kind": "open_url", "url": exact_hit["final_url"], "prefer_chrome": True, "label": exact_hit.get("skill_id") or "Cached link"})
            if outcome.get("executed"):
                trace["cache_hit"] = True
                return _done(str(outcome.get("message") or exact_hit["reply"]), "local_action", "completed", "task_cache", trace, action_result=outcome)

        context_spans, cache_ref = self._load_system2_context(cmd)
        attn = prune_context_for_system2(
            query=cmd,
            spans=context_spans,
            max_tokens=self.container.decision.context_token_budget,
        )
        trace["attention"] = attn.summary()
        pruned_ctx = attn.to_context_text()
        active_ctx = f" Active window: {active_title}." if (active_title and _references_active_window(cmd)) else ""
        system_prompt = (
            "You are NEXUS, the user's calm, direct local-first personal AI assistant. "
            "No fluff, no AI clichés, no robotic phrasing. Respond in 2–4 concise, practical sentences. "
            f"Mode: {mode}.{active_ctx} {pruned_ctx}"
        ).strip()
        res = self.container.llm.generate(
            prompt=cmd,
            system_prompt=system_prompt,
            fallback_text=f"Received command: '{cmd}'. Local Ollama ({self.container.settings.ollama_model}) is currently unreachable or returned no text.",
        )
        reply_text = (res.get("text") or "").strip() or f"No action executed for '{cmd}'."
        if res["provider"] in {"ollama", "llamacpp", "meshpool", "groq", "gemini", "openai"} and (res.get("text") or "").strip():
            self.container.task_cache.record_success(
                command=cmd,
                provider=res["provider"],
                reply=reply_text,
                skill_id="chat_reply",
            )
        self.container.vault.append_audit(
            "voice_command_processed",
            {
                "provider": res["provider"],
                "command_len": len(cmd),
                "mode": mode,
                "system1_route": harness_res.decision.route,
                "tokens_saved": attn.tokens_saved,
            },
        )
        st = "completed" if res["provider"] not in {"offline", "gemini_error", "gemini_unavailable"} else "failed"
        return _done(reply_text, res["provider"], st, harness_res.final_route, trace, cache_ref=cache_ref)
