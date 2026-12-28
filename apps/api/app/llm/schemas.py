from __future__ import annotations

"""
Strict JSON Schema & GBNF helpers for NexusOS local Qwen inference.

Used both by:
- Ollama (`format: <json_schema>` structured outputs)
- llama.cpp (`response_format: {type: "json_schema", ...}` / llguidance / GBNF)

Keeping schemas strictly aligned with `local_actions.py`, `graph/planner.py`,
and `agent/tools.py` eliminates malformed keys and retry loops on 1.5B–3B models.
"""

from typing import Any, Dict, List, Sequence


def action_classifier_schema(
    safe_apps: Sequence[str],
    safe_hotkeys: Sequence[str],
) -> Dict[str, Any]:
    """Strict JSON Schema covering all 7 `classify_action_with_ollama` variants."""
    app_enum = sorted({str(a).lower().strip() for a in safe_apps if str(a).strip()})
    hotkey_enum = sorted({str(h).lower().strip() for h in safe_hotkeys if str(h).strip()})

    variants: List[Dict[str, Any]] = [
        {
            "type": "object",
            "properties": {
                "kind": {"const": "open_url"},
                "url": {"type": "string", "minLength": 8, "maxLength": 500},
                "label": {"type": "string", "minLength": 1, "maxLength": 80},
            },
            "required": ["kind", "url", "label"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"const": "open_app"},
                "app": {"type": "string", "enum": app_enum} if app_enum else {"type": "string", "minLength": 1},
                "label": {"type": "string", "minLength": 1, "maxLength": 80},
            },
            "required": ["kind", "app", "label"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"const": "open_desktop_app"},
                "app": {"type": "string", "minLength": 1, "maxLength": 80},
                "label": {"type": "string", "minLength": 1, "maxLength": 80},
            },
            "required": ["kind", "app", "label"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"const": "uia_click"},
                "label": {"type": "string", "minLength": 1, "maxLength": 60},
            },
            "required": ["kind", "label"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"const": "hotkey"},
                "hotkey": {"type": "string", "enum": hotkey_enum} if hotkey_enum else {"type": "string", "minLength": 1},
            },
            "required": ["kind", "hotkey"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"const": "clarify"},
                "message": {"type": "string", "minLength": 3, "maxLength": 240},
            },
            "required": ["kind", "message"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"const": "none"},
            },
            "required": ["kind"],
            "additionalProperties": False,
        },
    ]

    return {
        "type": "object",
        "oneOf": variants,
    }


def youtube_graph_schema() -> Dict[str, Any]:
    """Strict JSON Schema matching `plan_task_graph` YouTube step nodes."""
    valid_nodes = [
        "navigate",
        "click_channel",
        "click_tab",
        "click_video",
        "verify_video",
        "verify_url",
    ]
    return {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "maxItems": 6,
                "items": {
                    "type": "object",
                    "properties": {
                        "node": {"type": "string", "enum": valid_nodes},
                        "label": {"type": "string", "minLength": 1, "maxLength": 120},
                        "url": {"type": "string", "maxLength": 400},
                        "query": {"type": "string", "maxLength": 120},
                        "tab_name": {"type": "string", "maxLength": 40},
                        "hint": {"type": "string", "maxLength": 120},
                        "contains": {"type": "string", "maxLength": 120},
                    },
                    "required": ["node", "label"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["steps"],
        "additionalProperties": False,
    }


def schema_to_openai_response_format(
    schema: Dict[str, Any],
    name: str = "nexus_output",
) -> Dict[str, Any]:
    """Wrap a JSON Schema dict for llama-server / OpenAI-compatible structured outputs."""
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": schema,
        },
    }
