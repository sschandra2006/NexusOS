from __future__ import annotations

"""
Generic LangGraph-style Step-Graph Planner for NEXUS (zero demo hardcoding).
Plans multi-step browser tasks (e.g. "open youtube and play <song>",
"open youtube, search for <query>, open channel and play video") cleanly using
parameterized DOM nodes, with single-pass local LLM (default qwen2.5:3b) fallback for free-form goals.
"""

import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from app.voice.stt import clean_dictation_text


_MULTISTEP_HINTS = (
    "and open",
    "and play",
    "and select",
    "and click",
    "and watch",
    "and search",
    "and then",
    "channel",
    "first video",
    "any video",
    "song",
)


def is_multistep_browser_command(command: str) -> bool:
    low = (command or "").lower()
    if "youtube" in low and any(w in low for w in ("search", "play", "channel", "video", "song", "select", "watch", "music")):
        return True
    if any(h in low for h in _MULTISTEP_HINTS) and any(w in low for w in ("youtube", "chrome", "browser", "website", "google")):
        return True
    return False


def _clean_query(raw: str) -> str:
    q = (raw or "").strip(" .,;!?\"'")
    q = re.split(r"[,;]", q)[0].strip()
    q = re.sub(r"^(?:for|of|about)\s+", "", q, flags=re.IGNORECASE).strip()
    q = re.sub(r"\s+(?:and then|and|then)\s*$", "", q, flags=re.IGNORECASE).strip()
    q = re.sub(
        r"\b(?:in it|on youtube|in youtube|for youtube|in chrome|on chrome|in browser|please)\b",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip(" ,;")
    q = re.sub(
        r"\s+(?:(?:youtube|yt|official)\s+)?channel$",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip(" ,;")
    return re.sub(r"\s{2,}", " ", q).strip()


_AMBIGUOUS_QUERIES = frozenset({
    "youtube", "chrome", "it", "a video", "any video", "a song", "song",
    "something", "anything", "video", "videos", "him", "her", "that", "this",
})


def plan_youtube_graph(command: str) -> Optional[Dict[str, Any]]:
    """
    Generic multi-step YouTube planner covering natural voice phrasings:
    - 'open youtube and play <song or video>'
    - 'open youtube, search for <query>, open its channel and play a video'
    - 'open chrome, search youtube for <query>'
    - 'play <query> on youtube'
    - 'open <channel> channel on youtube'
    """
    text = clean_dictation_text(command)
    low = text.lower()
    if "youtube" not in low:
        return None

    wants_channel = "channel" in low
    wants_play = any(w in low for w in ("play", "select", "watch", "open any", "first video", "video", "song"))

    query = ""
    patterns = [
        r"use\s+(?:the\s+|this\s+)?(?:existing\s+|open\s+|opened\s+)?youtube(?:\s+(?:website|app|tab|page))?\s+(?:and|then|,)?\s*(?:play|watch|search(?:\s+for)?)\s+([^,;]+?)(?:[,;]|$)",
        r"search\s+(?:for|of|about)?\s*([^,;]+?)\s*(?:[,;]|\s+(?:and|then)\s+)\s*(?:open|go to|click|select|play|watch|visit)",
        r"search\s+youtube\s+for\s+([^,;]+?)(?:[,;]|$)",
        r"search\s+(?:for|of|about)?\s*([^,;]+?)\s+(?:in it|on youtube|in youtube|for youtube)(?:[,;]|$)",
        r"search\s+(?:for|of|about)?\s*([^,;]+?)(?:[,;]|$)",
        r"youtube(?:\s+(?:website|app|tab|page))?\s*(?:[,;]|\s+(?:and|then)\s+)\s*(?:play|watch|put on|listen to)\s+([^,;]+?)(?:[,;]|$)",
        r"(?:play|watch|find|put on)\s+([^,;]+?)\s+(?:on|in)\s+youtube",
        r"open\s+([^,;]+?)\s+channel",
    ]
    for pat in patterns:
        m = re.search(pat, low)
        if m:
            cand = _clean_query(m.group(1))
            if cand and cand not in _AMBIGUOUS_QUERIES:
                query = cand
                break

    # Preserve original user casing for display/search when possible
    if query:
        orig_m = re.search(re.escape(query), text, flags=re.IGNORECASE)
        if orig_m:
            query = orig_m.group(0).strip()

    if not query:
        return None

    # Optional single-word genre/topic hint before "video" (e.g. "play an anime video")
    video_hint = ""
    vh = re.search(
        r"\b(?:select|play|watch|open)\s+(?:(?:any|an|a|the|first)\b\s*)?([a-z0-9]{2,24})\s+video\b",
        low,
    )
    if vh:
        hint = vh.group(1).strip()
        if hint and hint not in {"any", "an", "a", "the", "first", "one", "that", "youtube", "chrome", "its"}:
            video_hint = hint

    steps: List[Dict[str, Any]] = [
        {
            "id": "navigate_search",
            "node": "navigate",
            "label": f"Open YouTube search: {query}",
            "url": f"https://www.youtube.com/results?search_query={quote_plus(query)}",
            "status": "pending",
        }
    ]
    if wants_channel:
        steps.append(
            {
                "id": "open_channel",
                "node": "click_channel",
                "label": f"Open channel matching '{query}'",
                "query": query,
                "status": "pending",
            }
        )
        steps.append(
            {
                "id": "open_videos_tab",
                "node": "click_tab",
                "label": "Open channel Videos tab",
                "tab_name": "Videos",
                "status": "pending",
            }
        )
    if wants_play:
        lbl = (
            f"Select & play '{video_hint}' video"
            if video_hint
            else ("Select & play a video from channel" if wants_channel else f"Play top video for '{query}'")
        )
        steps.append(
            {
                "id": "play_video",
                "node": "click_video",
                "label": lbl,
                "hint": video_hint,
                "status": "pending",
            }
        )
        steps.append(
            {
                "id": "verify_playback",
                "node": "verify_video",
                "label": "Verify video page & playback started",
                "status": "pending",
            }
        )
    elif not wants_channel:
        steps.append(
            {
                "id": "verify_results",
                "node": "verify_url",
                "label": "Verify YouTube search results loaded",
                "contains": "youtube.com/results",
                "status": "pending",
            }
        )

    return {
        "goal": text,
        "planner": "youtube_graph",
        "site": "youtube",
        "skill_id": "youtube_channel_video" if wants_channel else ("youtube_play" if wants_play else "youtube_search"),
        "query": query,
        "steps": steps,
    }


def plan_task_graph(command: str, llm=None) -> Dict[str, Any]:
    """
    Build a structured step graph for any multi-step web command.
    Uses fast parameterized recipes first, then a single local LLM JSON call if needed.
    """
    yt = plan_youtube_graph(command)
    if yt is not None:
        return yt

    cleaned = clean_dictation_text(command)
    low = cleaned.lower()

    # Generic web search recipe ("search X on google", "open chrome and search X", "search X in chrome")
    g_patterns = [
        r"(?:open|launch|start)\s+(?:google\s+|microsoft\s+)?(?:chrome|edge|browser)\s*(?:,|and|then|\s+to)\s*(?:search|google|find|look\s+up)\s+(?:for\s+)?([^,;]+?)$",
        r"search\s+(?:for\s+)?([^,;]+?)\s+(?:on|in)\s+(?:google|chrome|edge|browser)",
    ]
    for gp in g_patterns:
        g_match = re.search(gp, low)
        if g_match and "youtube" not in low:
            q = _clean_query(g_match.group(1))
            q = re.sub(r"\s+(?:on|in)\s+(?:google|chrome|edge|browser)$", "", q, flags=re.IGNORECASE).strip(" ,;")
            if q and q not in _AMBIGUOUS_QUERIES:
                return {
                    "goal": cleaned,
                    "planner": "web_search_graph",
                    "site": "google",
                    "skill_id": "web_search",
                    "query": q,
                    "steps": [
                        {
                            "id": "navigate_google",
                            "node": "navigate",
                            "label": f"Search Google for '{q}'",
                            "url": f"https://www.google.com/search?q={quote_plus(q)}",
                            "status": "pending",
                        },
                        {
                            "id": "verify_page",
                            "node": "verify_url",
                            "label": "Verify search results loaded",
                            "contains": "google.com/search",
                            "status": "pending",
                        },
                    ],
                }

    # Single-pass local LLM planner fallback ONLY for YouTube multi-step goals
    # (prevents hallucinating click_channel/click_tab('Videos') on Google or other websites!)
    if llm is not None and llm.active_provider() == "ollama" and "youtube" in low:
        prompt = (
            f'User goal: "{cleaned}"\n'
            "Create a short JSON step graph using ONLY these node types:\n"
            '- {"node":"navigate","label":"...","url":"https://..."}\n'
            '- {"node":"click_channel","label":"...","query":"channel name"}\n'
            '- {"node":"click_tab","label":"...","tab_name":"Videos"}\n'
            '- {"node":"click_video","label":"...","hint":"optional keyword"}\n'
            '- {"node":"verify_video","label":"Verify video playback"}\n'
            'Return ONLY JSON: {"steps":[...]}'
        )
        try:
            from app.llm.schemas import youtube_graph_schema

            fast_fn = getattr(llm, "generate_fast_json", None)
            if callable(fast_fn):
                schema = youtube_graph_schema()
                try:
                    raw = fast_fn(
                        prompt=prompt,
                        system_prompt="Output strict JSON only. No explanations, no markdown.",
                        json_schema=schema,
                    ) or ""
                except TypeError:
                    raw = fast_fn(prompt=prompt, system_prompt="Output strict JSON only. No explanations, no markdown.") or ""
            else:
                res = llm.generate(prompt=prompt, system_prompt="Output strict JSON only.", fallback_text='{"steps":[]}')
                raw = res.get("text", "")
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if m:
                data = json.loads(m.group(0))
                raw_steps = data.get("steps") or []
                valid_nodes = {"navigate", "click_channel", "click_tab", "click_video", "verify_video", "verify_url"}
                steps = []
                for idx, st in enumerate(raw_steps[:6]):
                    if isinstance(st, dict) and st.get("node") in valid_nodes:
                        st["id"] = f"step_{idx + 1}"
                        st["status"] = "pending"
                        steps.append(st)
                if steps:
                    return {
                        "goal": cleaned,
                        "planner": "ollama_graph_planner",
                        "site": "web",
                        "skill_id": "custom_web_graph",
                        "steps": steps,
                    }
        except Exception:
            pass

    return {
        "goal": cleaned,
        "planner": "unmatched",
        "site": "none",
        "steps": [],
    }
