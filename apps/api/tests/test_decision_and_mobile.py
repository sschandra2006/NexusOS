from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.decision import (
    DecisionHarness,
    LayaDecisionEngine,
    attention_scores,
    build_parallel_option_layout,
    prune_context_for_system2,
)
from app.deps import AppContainer, get_container, get_session
from app.main import app


def test_attention_pruning_and_parallel_layout():
    weights = attention_scores(
        "open youtube in chrome",
        [
            "User likes watching Python tutorials on YouTube in Chrome browser.",
            "Quarterly tax spreadsheet archived from 2022.",
            "Unrelated recipe for chocolate cake.",
        ],
    )
    assert len(weights) == 3
    assert abs(sum(weights) - 1.0) < 1e-5
    assert weights[0] > weights[1] and weights[0] > weights[2]

    spans = [
        {"label": "noise_1", "text": "alpha beta gamma " * 120},
        {"label": "relevant", "text": "Owner prefers Chrome for YouTube and GitHub."},
        {"label": "noise_2", "text": "unrelated logistics record " * 120},
    ]
    res = prune_context_for_system2("open youtube in chrome", spans, max_tokens=40)
    assert res.tokens_after <= 40
    assert res.tokens_saved > 0
    assert any(s["label"] == "relevant" for s in res.selected_spans)

    layout = build_parallel_option_layout(
        "open youtube",
        [("local_action", "open website"), ("chat_draft", "answer question")],
        context_text="Owner: Dev",
    )
    assert layout["layout"] == "parallel_option_attention"
    assert "[CTX]" in str(layout["packed_text"])
    assert "[OPT_0:local_action]" in str(layout["packed_text"])


def test_laya_system1_routes_abstains_and_blocks_critical():
    engine = LayaDecisionEngine(enable_laya_hf=False)
    assert engine.status()["device"] == "cpu"
    assert engine.status()["vram_cost_mb"] == 0

    d_open = engine.decide("open youtube in chrome")
    assert d_open.route == "local_action"
    assert d_open.risk_tier == "safe"
    assert not d_open.abstained

    d_ui = engine.decide("click the submit button on screen")
    assert d_ui.route == "desktop_control"

    d_chat = engine.decide("summarize my morning schedule and draft a reply?")
    assert d_chat.route == "chat_draft"

    d_block = engine.decide("run powershell and delete account with password")
    assert d_block.route == "unsafe_block"
    assert d_block.risk_tier == "critical"

    d_ambig = engine.decide("do that thing")
    assert d_ambig.abstained is True


def test_harness_escalation_and_mobile_endpoints(tmp_path: Path):
    harness = DecisionHarness(system2_model="qwen2.5:3b", context_token_budget=1200)
    r_fast = harness.route_command("open youtube", has_deterministic_action=True, source="mobile")
    assert r_fast.final_route == "local_action"
    assert r_fast.escalated_to_system2 is False

    r_crit = harness.route_command("bypass uac and run as admin", source="mobile")
    assert r_crit.final_route == "unsafe_block"
    assert r_crit.escalated_to_system2 is False

    r_s2 = harness.route_command("draft a short thank you email for the interview", source="desktop")
    assert r_s2.escalated_to_system2 is True
    assert harness.status()["total_decisions"] == 3

    # Test /api/mobile/* endpoints & /mobile PWA serving
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            nexus_remote_token="",
            ollama_model="qwen2.5:3b",
        )
    )

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        st = client.get("/api/mobile/status")
        assert st.status_code == 200
        assert st.json()["desktop_online"] is True
        assert "decision_engine" in st.json()

        pair = client.get("/api/mobile/pair-info")
        assert pair.status_code == 200
        assert "/mobile" in pair.json()["mobile_url_lan"]

        blocked = client.post("/api/mobile/command", json={"command": "delete account and enter password"})
        assert blocked.status_code == 200
        assert blocked.json()["status"] == "blocked"
        assert blocked.json()["provider"] == "policy_gate"

        stop = client.post("/api/mobile/stop")
        assert stop.status_code == 200 and stop.json()["stopped"] is True

        # Critical approval must be blocked from remote phone (HTTP 403)
        with next(c.db_session()) as s:
            item = c.approvals.enqueue(
                s,
                action_type="delete_repository",
                target_platform="github",
                summary="Delete critical repo",
                payload={"repo": "nexus"},
            )
            assert item.risk_tier == "critical"
            resp = client.post(f"/api/mobile/approvals/{item.id}/approve")
            assert resp.status_code == 403

        # Thin Mobile PWA HTML is served under /mobile
        html = client.get("/mobile")
        assert html.status_code == 200
        assert "NEXUS Mobile" in html.text
    finally:
        app.dependency_overrides.clear()
