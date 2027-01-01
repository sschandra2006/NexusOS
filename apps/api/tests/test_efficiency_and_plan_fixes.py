from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlmodel import Session

from app.agent.tools import _policy_gate, select_tools_for_command
from app.approvals.service import ApprovalService
from app.connectors.cloudflare import CloudflareConnector
from app.core.config import Settings
from app.core.security import SecretVault
from app.core.vault import VaultManager
from app.decision.attention import similarity_scores
from app.decision.harness import DecisionHarness
from app.decision.laya_engine import LayaDecisionEngine, _score_risk
from app.llm.llamacpp_client import LlamaCppClient
from app.llm.provider import LLMProvider
from app.memory.task_cache import TaskCache
from app.models.db import create_db_engine
from app.rag.vector_store import LocalVectorStore
from app.skillops.engine import SkillOpsEngine


def test_similarity_scores_do_not_collapse_with_pool_size():
    pool = ["open youtube", "open gmail"] + [f"unrelated task number {i} alpha beta" for i in range(60)]
    scores = similarity_scores("open youtube", pool)
    assert scores[0] == 1.0
    assert scores[1] < 0.8
    assert max(scores[2:]) < 0.2


def test_task_cache_exact_hit_skips_disk_rewrite_until_threshold(tmp_path: Path):
    cache = TaskCache(tmp_path)
    assert cache.record_success("open github", "local_action", "Opened GitHub", skill_id="open_github")
    with patch.object(cache, "_save", wraps=cache._save) as spy:
        for _ in range(5):
            hit = cache.lookup_exact("open github")
            assert hit is not None
        assert spy.call_count == 0


def test_vector_store_caches_in_memory_until_modified(tmp_path: Path):
    vs = LocalVectorStore(tmp_path / "vectors")
    vs.upsert_document("doc1", "Python Guide", "note", "FastAPI and SQLite performance tips")
    with patch.object(Path, "read_text", wraps=Path.read_text) as spy:
        r1 = vs.search("FastAPI")
        r2 = vs.search("SQLite")
        assert len(r1) == 1 and len(r2) == 1
        assert spy.call_count == 0


def test_skillops_retrieve_filters_unrelated_queries(tmp_path: Path):
    sk = SkillOpsEngine(tmp_path)
    assert sk.retrieve("completely unrelated quantum astrophysics poetry") == []


def test_laya_word_boundary_avoids_false_positives():
    tier, _ = _score_risk("write a blog post about css")
    assert tier == "safe"
    tier2, _ = _score_risk("apply styling to the navbar")
    assert tier2 == "safe"
    tier3, _ = _score_risk("format this paragraph nicely")
    assert tier3 == "safe"


def test_harness_does_not_escalate_minilm_local_action():
    class FakeMiniLM:
        def classify(self, _cmd: str):
            return {"route": "local_action", "score": 0.91, "margin": 0.35}

        def status(self):
            return {"enabled": True, "loaded": True}

    h = DecisionHarness(system1=LayaDecisionEngine(enable_laya_hf=False), minilm_router=FakeMiniLM())
    res = h.route_command("hmm maybe do that thing", has_deterministic_action=False)
    assert res.final_route == "local_action"
    assert res.escalated_to_system2 is False
    assert h.status()["minilm_router"]["loaded"] is True


def test_llamacpp_normalizes_trailing_v1():
    s = Settings(llamacpp_base_url="http://localhost:8080/v1/")
    client = LlamaCppClient(s)
    assert client.base_url == "http://localhost:8080"
    client.close()


def test_meshpool_provider_status_and_v1_url():
    s = Settings(meshpool_enabled=True, meshpool_base_url="http://localhost:8080")
    p = LLMProvider(s)
    assert p._meshpool_v1_url() == "http://localhost:8080/v1"
    st = p.status()
    assert st["meshpool_enabled"] == "true"
    assert st["meshpool_url"] == "http://localhost:8080/v1"
    assert "llamacpp_configured" in st
    p.close()


def test_agent_tool_slicer_and_hidden_max_chars_override():
    from app.agent.tools import build_ollama_tools, dispatch_tool

    assert "create_document" in select_tools_for_command("create document about quarterly roadmap")
    assert "create_drawing" in select_tools_for_command("draw a red rocket")
    assert "get_datetime" in select_tools_for_command("what time is it right now")
    schemas = {t["function"]["name"]: t["function"]["parameters"] for t in build_ollama_tools(["browser_snapshot"])}
    assert "max_chars" not in (schemas["browser_snapshot"].get("properties") or {})
    fake_browser = MagicMock()
    fake_browser.snapshot.return_value = {"ok": True, "snapshot": "hello"}
    dispatch_tool("browser_snapshot", {}, browser_engine=fake_browser, desktop_engine=MagicMock(), max_chars_override=2200)
    fake_browser.snapshot.assert_called_once_with(max_chars=2200)


def test_cloudflare_connect_rejects_401(tmp_path: Path):
    sv = SecretVault(tmp_path / "secrets", use_keyring=False)
    cf = CloudflareConnector(sv)
    fake_resp = SimpleNamespace(status_code=401, json=lambda: {"success": False})
    with patch("app.connectors.cloudflare.httpx.Client") as mock_cli:
        mock_cli.return_value.__enter__.return_value.get.return_value = fake_resp
        try:
            cf.connect("main", {"access_token": "bad_token_1234567890", "extra": {"verify": True}})
            assert False, "Expected ValueError on 401"
        except ValueError as exc:
            assert "401" in str(exc)


def test_approval_service_logs_preferences_and_preserves_manual_ready(tmp_path: Path):
    vault = VaultManager(tmp_path)
    engine = create_db_engine(vault.db_path)

    class FakeConnector:
        def execute_approved_action(self, action_type, payload):
            return {"status": "manual_ready", "payload": payload}

    reg = MagicMock()
    reg.get.return_value = FakeConnector()
    svc = ApprovalService(vault, reg, default_ttl_sec=300)

    with Session(engine) as session:
        item = svc.enqueue(
            session,
            action_type="linkedin_post",
            target_platform="linkedin",
            summary="Share update",
            payload={"text": "Draft v1"},
        )
        updated = svc.decide(
            session,
            item.id,
            "approve",
            edited_payload={"text": "Edited final draft"},
            channel="local",
        )
        assert updated.status == "executed"
        assert json.loads(updated.result_json)["status"] == "manual_ready"

        item2 = svc.enqueue(
            session,
            action_type="linkedin_post",
            target_platform="linkedin",
            summary="Second draft",
            payload={"text": "Draft v2"},
        )
        svc.decide(session, item2.id, "reject", channel="local")

    pref_file = vault.root / "training" / "preferences.jsonl"
    assert pref_file.exists()
    rows = [json.loads(line) for line in pref_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 2
    assert rows[0]["decision"] == "edited_approve"
    assert rows[0]["draft_before"]["text"] == "Draft v1"
    assert rows[0]["final_edit"]["text"] == "Edited final draft"
    assert rows[1]["decision"] == "rejected"


def test_floating_mic_imports_os():
    repo_root = Path(__file__).resolve().parents[3]
    src = (repo_root / "apps" / "desktop" / "floating_mic.pyw").read_text(encoding="utf-8")
    assert "\nimport os\n" in src
    assert "NEXUS_API_PORT" in src
    assert "MAX_RECORD_SECONDS" in src
    compile(src, "floating_mic.pyw", "exec")


def test_train_lora_dry_run_3b_preset(tmp_path: Path):
    import subprocess

    ds = tmp_path / "style_examples.jsonl"
    rows = [
        {"messages": [{"role": "user", "content": f"msg {i}"}, {"role": "assistant", "content": f"reply {i}"}]}
        for i in range(25)
    ]
    ds.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    repo_root = Path(__file__).resolve().parents[3]
    proc = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "train_nexus_lora.py"),
            "--preset",
            "3b",
            "--dataset",
            str(ds),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["preset"] == "3b"
    assert out["base_model"] == "Qwen/Qwen2.5-3B-Instruct"
    assert out["hyperparams"]["optim"] == "paged_adamw_8bit"
    assert out["hyperparams"]["gradient_accumulation_steps"] == 16
    assert out["hyperparams"]["packing"] is False
    assert out["dataset"]["format"] == "jsonl"
