from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.graph import StepGraphExecutor, is_multistep_browser_command, plan_task_graph
from app.main import app
from app.voice import LocalVoiceManager, clean_dictation_text


def test_wispr_dictation_cleanup():
    raw = "um uh open the the youtube in chrome and play Boom boom song"
    cleaned = clean_dictation_text(raw)
    assert "um" not in cleaned.lower().split()
    assert "uh" not in cleaned.lower().split()
    assert "the the" not in cleaned.lower()
    assert "YouTube" in cleaned
    assert "Chrome" in cleaned
    assert "Boom boom" in cleaned


def test_step_graph_youtube_museasia_and_aeroplane(tmp_path: Path):
    cmd1 = "open youtube in chrome and in youtube search for muse asia and open its channel and select any anime video"
    assert is_multistep_browser_command(cmd1) is True
    p1 = plan_task_graph(cmd1)
    assert p1["planner"] == "youtube_graph"
    nodes1 = [s["node"] for s in p1["steps"]]
    assert nodes1 == ["navigate", "click_channel", "click_tab", "click_video", "verify_video"]
    assert "muse+asia" in p1["steps"][0]["url"].lower()
    assert p1["steps"][3]["hint"] == "anime"

    cmd2 = "open youtube and search of aeroplane in it and play it"
    assert is_multistep_browser_command(cmd2) is True
    p2 = plan_task_graph(cmd2)
    assert p2["planner"] == "youtube_graph"
    nodes2 = [s["node"] for s in p2["steps"]]
    assert nodes2 == ["navigate", "click_video", "verify_video"]
    assert "aeroplane" in p2["steps"][0]["url"].lower()

    # Dry-run execution + history persistence
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            ollama_model="qwen2.5:3b",
        )
    )
    ex = StepGraphExecutor(c.vault, llm=c.llm)
    res = ex.run_command(cmd1, dry_run=True, source="desktop")
    assert res["ok"] is True
    assert res["status"] == "completed"
    assert all(s["status"] == "passed" for s in res["steps"])
    assert len(ex.list_history()) == 1
    ex.clear_history()
    assert len(ex.list_history()) == 0


def test_voice_and_graph_api_routes(tmp_path: Path):
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            ollama_model="qwen2.5:3b",
        )
    )
    vm = LocalVoiceManager(c.vault.root)
    st_vm = vm.status()
    assert st_vm["faster_whisper_installed"] is True
    assert "ref_voice_exists" not in st_vm
    assert "f5_tts_cached" not in st_vm

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        vs = client.get("/api/voice/status")
        assert vs.status_code == 200
        assert vs.json()["faster_whisper_installed"] is True

        cl = client.post("/api/voice/clean", json={"text": "um open youtube and play Boom boom song"})
        assert cl.status_code == 200
        assert "Boom boom" in cl.json()["cleaned"]

        gp = client.post("/api/graph/run", json={"command": "open youtube and search for aeroplane and play it", "dry_run": True})
        assert gp.status_code == 200
        assert gp.json()["ok"] is True
        assert len(gp.json()["steps"]) == 3

        gh = client.get("/api/graph/history")
        assert gh.status_code == 200 and len(gh.json()) == 1

        gs = client.post("/api/graph/stop")
        assert gs.status_code == 200 and gs.json()["stopped"] is True
    finally:
        app.dependency_overrides.clear()


def test_stt_decoder_avoids_pyav_metadata_errors(tmp_path: Path):
    """Regression test: decoding real PCM WAV must NOT fail with PyAV 19 `metadata_errors`."""
    import math
    import struct
    import wave
    from app.voice.stt import transcribe_wispr_local

    wav_path = tmp_path / "tone.wav"
    sr = 16000
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(sr):  # 1.0s low tone
            val = int(1000 * math.sin(2.0 * math.pi * 440.0 * i / sr))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))

    res = transcribe_wispr_local(wav_path.read_bytes(), suffix=".wav")
    assert "metadata_errors" not in str(res.get("note", ""))
    assert res.get("decoder") in {"ffmpeg_pcm_float32", "wav_pcm_float32"}
    # A pure 440 Hz sine wave contains no speech — must NOT hallucinate prompt text.
    assert res.get("text", "") == ""
