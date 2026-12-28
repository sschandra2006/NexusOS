from __future__ import annotations

import importlib.machinery
import importlib.util
import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from app.core.config import Settings
from app.core.orchestrator import CommandOrchestrator, _references_active_window
from app.deps import AppContainer
from app.llm.provider import strip_reasoning_leak
from app.voice import stt


def _load_floating_mic_module():
    path = Path(__file__).resolve().parents[2] / "desktop" / "floating_mic.pyw"
    loader = importlib.machinery.SourceFileLoader("floating_mic_mod", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_whisper_model_selection_falls_back_cleanly_to_base(monkeypatch):
    monkeypatch.setenv("NEXUS_WHISPER_MODEL", "nonexistent-huge-model")
    assert stt._resolve_whisper_model_name() == "base"
    monkeypatch.setenv("NEXUS_WHISPER_MODEL", "base")
    assert stt._resolve_whisper_model_name() == "base"


def test_whisper_model_prefers_small_en_when_env_unset(monkeypatch):
    monkeypatch.delenv("NEXUS_WHISPER_MODEL", raising=False)
    real_exists = Path.exists

    def _fake_exists(self):
        if self.name == "models--Systran--faster-whisper-small.en":
            return True
        return real_exists(self)

    with patch.object(Path, "exists", _fake_exists):
        assert stt._resolve_whisper_model_name() == "small.en"


def test_english_only_rejects_arabic_devanagari_and_cjk():
    assert stt._is_english_latin_text("Open Chrome and search blackmythwukong") is True
    assert stt._is_english_latin_text("همان عبن كرومان سرحبون هم") is False
    assert stt._is_english_latin_text("क्रोम खोलो और खोजो") is False
    assert stt._is_english_latin_text("打开浏览器搜索") is False


def test_stt_does_not_pass_biasing_initial_prompt(tmp_path: Path):
    wav_path = tmp_path / "loud.wav"
    sr = 16000
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(4800):
            frames.extend(struct.pack("<h", int(5000 * math.sin(2.0 * math.pi * 240.0 * i / sr))))
        wf.writeframes(bytes(frames))

    seen_kwargs = {}

    class _FakeModel:
        def transcribe(self, _audio, **kwargs):
            seen_kwargs.update(kwargs)
            seg = SimpleNamespace(text="Open Notepad", no_speech_prob=0.05, avg_logprob=-0.12)
            return [seg], SimpleNamespace(language="en")

    with patch.object(stt, "_CACHED_MODEL", _FakeModel()):
        res = stt.transcribe_wispr_local(wav_path.read_bytes(), suffix=".wav")
    assert res["ok"] is True
    assert "initial_prompt" not in seen_kwargs
    assert seen_kwargs["language"] == "en"


def test_stt_normalizes_quiet_speech_without_amplifying_silence():
    silence = np.full(3200, 0.001, dtype=np.float32)
    out_silence = stt._normalize_speech_audio(silence)
    assert float(np.sqrt(np.mean(out_silence ** 2))) < 0.002

    quiet_t = np.arange(3200, dtype=np.float32) / 16000.0
    quiet = 0.015 + 0.02 * np.sin(2.0 * np.pi * 300.0 * quiet_t)
    out_quiet = stt._normalize_speech_audio(quiet)
    assert abs(float(np.mean(out_quiet))) < 1e-4
    assert float(np.sqrt(np.mean(out_quiet ** 2))) > float(np.sqrt(np.mean((quiet - quiet.mean()) ** 2)))
    assert float(np.max(np.abs(out_quiet))) <= 0.96


def test_floating_mic_resamples_48k_stereo_and_prefers_wasapi():
    mod = _load_floating_mic_module()
    devices = [
        {"index": 1, "name": "Microphone Array (2- Intel Smart Sound)", "hostapi": "MME", "channels": 4, "samplerate": 44100},
        {"index": 9, "name": "Microphone Array (2- Intel Smart Sound)", "hostapi": "Windows WASAPI", "channels": 2, "samplerate": 48000},
        {"index": 21, "name": "Microphone (Realtek HD Audio Mic input)", "hostapi": "Windows WDM-KS", "channels": 2, "samplerate": 44100},
    ]
    idx, sr, ch, label = mod._pick_input_device(saved=None, devices=devices, default_idx=1)
    assert idx == 9
    assert sr == 48000
    assert ch == 1
    assert "WASAPI" in label

    # Saved unplugged mic falls back cleanly to auto WASAPI
    idx2, sr2, _, _ = mod._pick_input_device(saved={"index": 99, "name": "USB Headset"}, devices=devices, default_idx=1)
    assert idx2 == 9 and sr2 == 48000

    # Saved Realtek mic is respected by name
    idx3, sr3, _, _ = mod._pick_input_device(saved={"index": 21, "name": "Microphone (Realtek HD Audio Mic input)"}, devices=devices, default_idx=1)
    assert idx3 == 21 and sr3 == 44100

    # 1.0 s of quiet 48 kHz stereo speech-like sine with DC offset -> 16 kHz mono PCM16, boosted & clean
    t = np.arange(48000, dtype=np.float32) / 48000.0
    sig = 0.05 + 0.025 * np.sin(2.0 * np.pi * 400.0 * t)
    stereo = np.stack([sig, sig], axis=1)
    pcm16 = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)
    out_bytes = mod._condition_audio_to_16k_pcm16(pcm16, src_sr=48000, target_sr=16000)
    out_samples = np.frombuffer(out_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    assert 15990 <= out_samples.size <= 16010
    assert abs(float(np.mean(out_samples))) < 0.01
    assert float(np.sqrt(np.mean(out_samples ** 2))) > 0.05
    assert float(np.max(np.abs(out_samples))) <= 0.96


def test_strip_reasoning_leak_handles_untagged_monologue_and_keeps_normal_text():
    raw_leak = (
        'Okay, the user said "We\'ll red Expone." Hmm, that\'s a bit unclear. '
        "Let me break it down and figure out what they meant..."
    )
    assert strip_reasoning_leak(raw_leak) == ""

    leak_with_answer = (
        "Okay, the user asked for the capital of France. Let me check.\n\n"
        "The capital of France is Paris."
    )
    assert strip_reasoning_leak(leak_with_answer) == "The capital of France is Paris."

    tagged = "<think>checking facts...</think>Paris is the capital of France."
    assert strip_reasoning_leak(tagged) == "Paris is the capital of France."

    normal = "Here is a quick summary: Python 3.13 improves error messages and adds experimental free-threading."
    assert strip_reasoning_leak(normal) == normal


def test_orchestrator_omits_unrelated_active_window_title_on_chat(tmp_path: Path):
    assert _references_active_window("What is the capital of France?") is False
    assert _references_active_window("Summarize what is on my screen") is True
    assert _references_active_window("Explain this error") is True

    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            nexus_agent_loop_enabled=False,
        )
    )
    orch = CommandOrchestrator(c)
    seen_sys = {}

    def _fake_generate(prompt: str, system_prompt: str = "", fallback_text=None):
        seen_sys["generic"] = system_prompt
        return {"provider": "ollama", "text": "Paris is the capital of France."}

    with patch.object(c.llm, "generate", side_effect=_fake_generate):
        orch.handle(
            "What is the capital of France?",
            active_title="AI Voice Flow Performance - Antigravity IDE",
            allow_gui_actions=False,
        )
    assert "Antigravity IDE" not in seen_sys["generic"]

    def _fake_generate_ref(prompt: str, system_prompt: str = "", fallback_text=None):
        seen_sys["screen"] = system_prompt
        return {"provider": "ollama", "text": "You appear to be viewing Antigravity IDE."}

    with patch.object(c.llm, "generate", side_effect=_fake_generate_ref):
        orch.handle(
            "What is on this screen right now?",
            active_title="AI Voice Flow Performance - Antigravity IDE",
            allow_gui_actions=False,
        )
    assert "Antigravity IDE" in seen_sys["screen"]


def test_local_actions_matches_conversational_antigravity_and_reasoning_leaks():
    from app.live.local_actions import parse_safe_local_action

    fake_apps = {"antigravity": r"C:\fake\Antigravity.lnk", "google chrome": r"C:\fake\Chrome.lnk"}
    with patch("app.live.local_actions.discover_start_menu_apps", return_value=fake_apps):
        for phrase in ("Hey! Open anti-gravity!", "Hey, open Antigravity", "Please open anti gravity."):
            act = parse_safe_local_action(phrase)
            assert act is not None, f"Expected match for {phrase!r}"
            assert act["kind"] == "open_desktop_app"
            assert act["app"] == "Antigravity"

    leak_qwen1 = 'We are in a mode where the user says "/no_think" and then "Hey! Open anti-gravity!".'
    leak_qwen2 = "But what's the correct answer here? The phrase 'open ion to gravity' isn't standard."
    assert strip_reasoning_leak(leak_qwen1) == ""
    assert strip_reasoning_leak(leak_qwen2) == ""


def test_whisper_cpu_threads_bounded_to_p_cores(monkeypatch):
    monkeypatch.delenv("NEXUS_WHISPER_CPU_THREADS", raising=False)
    with patch("os.cpu_count", return_value=16):
        assert stt._whisper_cpu_threads() == 6
    with patch("os.cpu_count", return_value=4):
        assert stt._whisper_cpu_threads() == 2
    monkeypatch.setenv("NEXUS_WHISPER_CPU_THREADS", "4")
    assert stt._whisper_cpu_threads() == 4
