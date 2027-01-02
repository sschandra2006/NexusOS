from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.decision import DecisionHarness
from app.decision.minilm_router import MiniLMIntentRouter, score_route_margins
from app.deps import AppContainer, get_container, get_session
from app.main import app
from app.voice import stt, stt_onnx


def _make_wav_bytes(freq: float = 240.0, frames: int = 4800, sr: int = 16000) -> bytes:
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        pcm = bytearray()
        for i in range(frames):
            pcm.extend(struct.pack("<h", int(5000 * math.sin(2.0 * math.pi * freq * i / sr))))
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


def test_voice_reference_route_removed(tmp_path: Path):
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
        )
    )

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        assert client.get("/api/voice/reference").status_code == 404
        vs = client.get("/api/voice/status")
        assert vs.status_code == 200
        body = vs.json()
        assert "ref_voice_exists" not in body
        assert "f5_tts_cached" not in body
        assert "chatterbox_installed" not in body
        assert "openvoice_installed" not in body
    finally:
        app.dependency_overrides.clear()


def test_voice_log_disabled_by_default(monkeypatch, tmp_path: Path):
    fake_log = tmp_path / "voice.log"
    monkeypatch.delenv("NEXUS_VOICE_LOG", raising=False)
    monkeypatch.setattr(stt, "_VOICE_LOG_PATH", fake_log)
    stt._log_stt("transcribe_ok", text="Open Chrome")
    assert not fake_log.exists()


def test_phonetic_cleanup_fixes_homophones_without_collateral():
    assert stt.clean_dictation_text("play low five beats on you tube") == "Play lo-fi beats on YouTube"
    assert stt.clean_dictation_text("open see code") == "Open VS Code"
    assert stt.clean_dictation_text("temperature below five degrees") == "Temperature below five degrees"
    assert "Boom boom" in stt.clean_dictation_text("play Boom boom song")


def test_whisper_uses_greedy_single_temp_no_initial_prompt(monkeypatch):
    monkeypatch.setenv("NEXUS_STT_ENGINE", "whisper")
    monkeypatch.delenv("NEXUS_WHISPER_BEAM_SIZE", raising=False)
    seen_kwargs = {}

    class _FakeModel:
        def transcribe(self, _audio, **kwargs):
            seen_kwargs.update(kwargs)
            return [SimpleNamespace(text="Open Notepad", no_speech_prob=0.05, avg_logprob=-0.1)], SimpleNamespace(language="en")

    with patch.object(stt, "_CACHED_MODEL", _FakeModel()):
        res = stt.transcribe_wispr_local(_make_wav_bytes(), suffix=".wav")
    assert res["ok"] is True
    assert seen_kwargs["beam_size"] == 1
    assert seen_kwargs["best_of"] == 1
    assert seen_kwargs["temperature"] == 0.0
    assert "initial_prompt" not in seen_kwargs


def test_onnx_stt_missing_runtime_falls_back_cleanly(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("NEXUS_STT_ENGINE", "parakeet")
    monkeypatch.setenv("NEXUS_STT_MODEL_DIR", str(tmp_path / "empty_stt"))
    audio = np.zeros(3200, dtype=np.float32)
    assert stt_onnx.transcribe_onnx_english(audio, engine="parakeet", model_dir=tmp_path / "empty_stt") is None
    assert stt.resolve_active_stt_engine().startswith("faster-whisper-")
    assert "YouTube" in stt_onnx.NEXUS_HOTWORDS
    assert "Antigravity" in stt_onnx.NEXUS_HOTWORDS
    assert "lo-fi" in stt_onnx.NEXUS_HOTWORDS


def test_minilm_router_missing_onnx_and_low_margin_abstention(tmp_path: Path):
    missing = MiniLMIntentRouter(onnx_path=tmp_path / "does_not_exist.onnx")
    assert missing.available is False
    assert missing.classify("open chrome") is None

    # Low margin check: top1=0.61, top2=0.58 -> margin=0.03 < 0.08
    ex_mat = np.array([[1.0, 0.0], [0.99, 0.14]], dtype=np.float32)
    ex_mat /= np.linalg.norm(ex_mat, axis=1, keepdims=True)
    _, top1, margin, _ = score_route_margins(np.array([1.0, 0.05], dtype=np.float32), ["local_action", "chat_draft"], ex_mat)
    assert top1 > 0.9 and margin < 0.08

    # Harness calls MiniLM only when Laya abstains
    def _fake_embed(text: str) -> np.ndarray:
        if "mail" in text.lower() or "bring up" in text.lower():
            return np.array([1.0, 0.0, 0.0], dtype=np.float32)
        return np.array([0.0, 1.0, 0.0], dtype=np.float32)

    router = MiniLMIntentRouter(
        embed_fn=_fake_embed,
        exemplars=[("local_action", "open mail"), ("chat_draft", "explain quantum")],
        min_score=0.7,
        min_margin=0.2,
    )
    harness = DecisionHarness(system2_model="qwen2.5:3b", minilm_router=router)
    # Ambiguous command where Laya abstains -> MiniLM resolves to desktop_control or local_action
    res = harness.route_command("bring up the thing")
    assert res.trace["minilm_used"] is True
    assert res.decision.engine == "minilm_onnx_int8"
    assert res.final_route == "local_action"
