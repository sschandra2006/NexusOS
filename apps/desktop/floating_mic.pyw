"""
NEXUS Always-On-Top Native Floating Controller Pill (Above ALL Windows Apps).

- Compact 58x58 crimson/carbon Mic button that smoothly expands on hover into
  [ Mic ] [ Dashboard ] [ Close ] without stealing focus from your active app.
- Win32 WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE + WDA_EXCLUDEFROMCAPTURE.
- [Mic]: Captures GetForegroundWindow() BEFORE listening -> records 16 kHz mono audio ->
  transcribes via local CPU faster-whisper -> executes via /api/settings/local-command.
- [Dashboard]: Opens NEXUS Dashboard (Credentials, Chat History, Hardware/VRAM, Mobile Relay)
  in a clean app window WITHOUT loading heavy GPU models.
- [Close]: Hides the floating mic pill and unloads idle models while keeping Alt+Space active.
  (Right-click menu → Quit NEXUS Completely performs full master shutdown.)
"""

from __future__ import annotations

from collections import deque
import ctypes
import http.client
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
POS_FILE = REPO_ROOT / "personal" / "voice" / "mic_pos.json"
MIC_DEVICE_FILE = REPO_ROOT / "personal" / "voice" / "mic_device.json"
VOICE_LOG_FILE = REPO_ROOT / "personal" / "logs" / "voice.log"
_API_PORT = int(os.environ.get("NEXUS_API_PORT") or "8000")
API_BASE = f"http://127.0.0.1:{_API_PORT}"
MAX_RECORD_SECONDS = 30.0
QUIT_EVENT_NAME = "Local\\NEXUS_Desktop_Quit"


def _log_voice(event: str, **fields) -> None:
    if (os.environ.get("NEXUS_VOICE_LOG") or "").strip().lower() not in {"1", "true", "yes"}:
        return
    try:
        VOICE_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        # Keep log bounded (~512 KB) without external dependencies.
        if VOICE_LOG_FILE.exists() and VOICE_LOG_FILE.stat().st_size > 512 * 1024:
            lines = VOICE_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            VOICE_LOG_FILE.write_text("\n".join(lines[-400:]) + "\n", encoding="utf-8")
        entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "src": "floating_mic", "event": event, **fields}
        with VOICE_LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
EVENT_MODIFY_STATE = 0x0002

MIC_SIZE = 58
BTN_SIZE = 38
PILL_W = 154
PILL_H = 58


def _load_pos(sw: int, sh: int) -> Tuple[int, int]:
    try:
        if POS_FILE.exists():
            d = json.loads(POS_FILE.read_text(encoding="utf-8"))
            x = max(8, min(sw - MIC_SIZE - 8, int(d.get("x", sw - 86))))
            y = max(8, min(sh - 100, int(d.get("y", sh - 130))))
            return x, y
    except Exception:
        pass
    return sw - 86, sh - 130


def _save_pos(x: int, y: int) -> None:
    try:
        POS_FILE.parent.mkdir(parents=True, exist_ok=True)
        POS_FILE.write_text(json.dumps({"x": int(x), "y": int(y)}), encoding="utf-8")
    except Exception:
        pass


def _load_mic_device() -> Optional[dict]:
    try:
        if MIC_DEVICE_FILE.exists():
            data = json.loads(MIC_DEVICE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and (data.get("name") or data.get("index") is not None):
                return data
    except Exception:
        pass
    return None


def _save_mic_device(index: Optional[int], name: str = "", hostapi: str = "") -> None:
    try:
        MIC_DEVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        if index is None and not name:
            if MIC_DEVICE_FILE.exists():
                MIC_DEVICE_FILE.unlink()
            return
        MIC_DEVICE_FILE.write_text(
            json.dumps({"index": index, "name": name, "hostapi": hostapi}),
            encoding="utf-8",
        )
    except Exception:
        pass


def _list_input_devices() -> list:
    import sounddevice as sd  # type: ignore

    devices = []
    for idx, d in enumerate(sd.query_devices()):
        max_ch = int(d.get("max_input_channels") or 0)
        if max_ch <= 0:
            continue
        try:
            ha_name = str(sd.query_hostapis(int(d["hostapi"]))["name"])
        except Exception:
            ha_name = ""
        devices.append(
            {
                "index": idx,
                "name": str(d.get("name") or f"Input {idx}").strip(),
                "hostapi": ha_name,
                "channels": max_ch,
                "samplerate": int(round(float(d.get("default_samplerate") or 16000))),
            }
        )
    return devices


def _pick_input_device(saved: Optional[dict] = None, devices: Optional[list] = None, default_idx: Optional[int] = None) -> Tuple[Optional[int], int, int, str]:
    """
    Pick the cleanest input device & native sample rate.
    - Respects user-selected mic in personal/voice/mic_device.json (matching by name first so index shifts stay safe).
    - Auto mode prefers Windows WASAPI matching the system default mic name (avoids MME resampling distortion).
    """
    if devices is None:
        try:
            devices = _list_input_devices()
        except Exception:
            return None, 16000, 1, "System Default"
    if not devices:
        return None, 16000, 1, "System Default"

    if default_idx is None:
        try:
            import sounddevice as sd  # type: ignore

            raw_def = sd.default.device[0]
            default_idx = int(raw_def) if raw_def is not None and int(raw_def) >= 0 else None
        except Exception:
            default_idx = None

    def _fmt(dev: dict) -> Tuple[int, int, int, str]:
        sr = int(dev.get("samplerate") or 16000)
        ch = 1 if int(dev.get("channels") or 1) >= 1 else 1
        ha = f" ({dev['hostapi']})" if dev.get("hostapi") else ""
        return int(dev["index"]), sr, ch, f"{dev['name']}{ha}"

    if isinstance(saved, dict):
        want_name = str(saved.get("name") or "").strip().lower()
        want_ha = str(saved.get("hostapi") or "").strip().lower()
        want_idx = saved.get("index")
        if want_name:
            exact = [d for d in devices if d["name"].lower() == want_name and (not want_ha or d["hostapi"].lower() == want_ha)]
            if exact:
                return _fmt(exact[0])
            by_name = [d for d in devices if d["name"].lower() == want_name]
            if by_name:
                return _fmt(by_name[0])
        if want_idx is not None:
            by_idx = [d for d in devices if d["index"] == int(want_idx)]
            if by_idx:
                return _fmt(by_idx[0])

    default_dev = next((d for d in devices if d["index"] == default_idx), None)
    if default_dev is not None:
        prefix = default_dev["name"].split("(")[0].strip().lower()[:18]
        if default_dev["hostapi"].lower() != "windows wasapi" and prefix:
            wasapi_match = [
                d for d in devices
                if d["hostapi"].lower() == "windows wasapi" and prefix in d["name"].lower()
            ]
            if wasapi_match:
                return _fmt(wasapi_match[0])
        return _fmt(default_dev)

    wasapi_any = [d for d in devices if d["hostapi"].lower() == "windows wasapi"]
    if wasapi_any:
        return _fmt(wasapi_any[0])
    return _fmt(devices[0])


def _condition_audio_to_16k_pcm16(audio_arr, src_sr: int, target_sr: int = 16000) -> bytes:
    """
    Condition raw captured mic audio (any native rate/channel count) to clean 16 kHz mono PCM16:
    1. Convert to float32 [-1, 1] and downmix to mono.
    2. Remove DC offset and low-frequency rumble via fast vectorized moving-average high-pass.
    3. Anti-alias boxcar smooth before downsampling + linear resample to 16 kHz via np.interp.
    4. Safe RMS/peak gain normalization (clamped to prevent clipping).
    """
    import numpy as np  # type: ignore

    arr = np.asarray(audio_arr)
    if arr.size == 0:
        return b""
    if np.issubdtype(arr.dtype, np.integer):
        scale = float(max(abs(np.iinfo(arr.dtype).min), np.iinfo(arr.dtype).max))
        x = arr.astype(np.float32) / scale
    else:
        x = arr.astype(np.float32, copy=False)
    if x.ndim == 2:
        x = x.mean(axis=1)
    elif x.ndim > 2:
        x = x.reshape(x.shape[0], -1).mean(axis=1)

    # Subtract DC mean + gentle moving-average high-pass (~71 Hz -3 dB) to kill laptop fan/AC rumble
    x = x - float(np.mean(x))
    win = max(1, int(round(src_sr / 160.0)))
    if 1 < win < x.size // 4:
        half = win // 2
        pad_left = np.full(half, float(x[0]), dtype=np.float64)
        pad_right = np.full(win - half, float(x[-1]), dtype=np.float64)
        padded = np.concatenate([pad_left, x.astype(np.float64), pad_right])
        pcs = np.cumsum(np.insert(padded, 0, 0.0))
        low = (pcs[win : win + x.size] - pcs[: x.size]) / float(win)
        x = x - low.astype(np.float32)

    if src_sr != target_sr and src_sr > 0 and x.size > 1:
        ratio = float(src_sr) / float(target_sr)
        if ratio > 1.05:
            # Band-limited Hamming-windowed sinc FIR low-pass before downsampling (prevents aliasing).
            cutoff = 0.45 * (float(target_sr) / float(src_sr))  # cycles/sample relative to src_sr
            taps = int(min(127, max(25, round(ratio * 16) * 2 + 1)))
            n = np.arange(taps, dtype=np.float64) - (taps - 1) / 2.0
            kernel = np.sinc(2.0 * cutoff * n) * np.hamming(taps)
            kernel_sum = float(np.sum(kernel))
            if kernel_sum > 0.0:
                kernel /= kernel_sum
            x = np.convolve(x, kernel.astype(np.float32), mode="same")
        out_len = max(1, int(round(x.size * (float(target_sr) / float(src_sr)))))
        t_src = np.linspace(0.0, 1.0, num=x.size, endpoint=False, dtype=np.float64)
        t_dst = np.linspace(0.0, 1.0, num=out_len, endpoint=False, dtype=np.float64)
        x = np.interp(t_dst, t_src, x).astype(np.float32)

    rms = float(np.sqrt(np.mean(x ** 2)))
    peak = float(np.max(np.abs(x)))
    if rms > 0.008 and peak > 0.0:
        # Cap boost at 4.0x so background noise during pauses isn't over-amplified.
        gain = min(4.0, 0.10 / rms, 0.92 / peak)
        if gain > 1.02 or gain < 0.98:
            x = x * gain
    x = np.clip(x, -1.0, 1.0)
    return (x * 32767.0).astype(np.int16).tobytes()


def _foreground_info() -> Tuple[Optional[int], str]:
    if sys.platform != "win32":
        return None, ""
    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return None, ""
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return hwnd, buf.value
    except Exception:
        return None, ""


def _ensure_backend_running(timeout_sec: float = 12.0) -> None:
    def _healthy() -> bool:
        try:
            with urllib.request.urlopen(f"{API_BASE}/api/health", timeout=0.9) as r:
                return r.status == 200
        except Exception:
            return False

    if _healthy():
        return
    if sys.platform == "win32":
        try:
            k32 = ctypes.windll.kernel32
            h = k32.OpenEventW(EVENT_MODIFY_STATE, False, "Local\\NEXUS_Desktop_Ensure")
            if h:
                k32.SetEvent(h)
                k32.CloseHandle(h)
        except Exception:
            pass
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _healthy():
            return
        time.sleep(0.25)


def _open_dashboard_window() -> None:
    """Open or focus the native NEXUS desktop app window (never a browser)."""
    _ensure_backend_running(timeout_sec=10.0)
    url = f"{API_BASE}/?view=dashboard"
    win_script = REPO_ROOT / "apps" / "desktop" / "nexus_window.pyw"
    pyw = REPO_ROOT / "apps" / "api" / ".venv" / "Scripts" / "pythonw.exe"
    exe = str(pyw if pyw.exists() else sys.executable)
    if win_script.exists():
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
            except Exception:
                pass
        subprocess.Popen(
            [exe, str(win_script), url],
            cwd=str(REPO_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    # Fallback only if nexus_window.pyw is missing
    launcher = REPO_ROOT / "apps" / "desktop" / "nexus_app.pyw"
    if launcher.exists():
        subprocess.Popen([exe, str(launcher)], cwd=str(REPO_ROOT))


def _unload_models() -> None:
    try:
        req = urllib.request.Request(f"{API_BASE}/api/settings/hardware/unload", method="POST")
        with urllib.request.urlopen(req, timeout=8) as _:
            pass
    except Exception:
        pass


def _trigger_full_shutdown() -> None:
    """Ask FastAPI to unload models & signal nexus_app.pyw, with direct Win32 fallback."""
    try:
        req = urllib.request.Request(f"{API_BASE}/api/mobile/internal/shutdown", method="POST")
        with urllib.request.urlopen(req, timeout=5) as _:
            pass
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            k32 = ctypes.windll.kernel32
            h = k32.OpenEventW(EVENT_MODIFY_STATE, False, QUIT_EVENT_NAME)
            if h:
                k32.SetEvent(h)
                k32.CloseHandle(h)
        except Exception:
            pass


def _warmup_whisper() -> None:
    try:
        req = urllib.request.Request(f"{API_BASE}/api/voice/warmup", method="POST")
        with urllib.request.urlopen(req, timeout=2.0) as _:
            pass
    except Exception:
        pass


def _stop_active_tasks() -> None:
    """Ask backend to immediately stop any running Step-Graph worker and desktop automation."""
    for path in ("/api/graph/stop", "/api/desktop/stop"):
        try:
            req = urllib.request.Request(f"{API_BASE}{path}", method="POST")
            with urllib.request.urlopen(req, timeout=3.0) as _:
                pass
        except Exception:
            pass


def _record_until_silence(
    stop_event: threading.Event,
    sr: int = 16000,
    on_level=None,
    device_pref: Optional[dict] = None,
) -> bytes:
    import numpy as np  # type: ignore
    import sounddevice as sd  # type: ignore

    if device_pref is None:
        device_pref = _load_mic_device()
    dev_idx, native_sr, cap_ch, _dev_label = _pick_input_device(device_pref)

    def _capture(use_device: Optional[int], use_sr: int, use_ch: int):
        frames = []
        pre_roll: deque = deque(maxlen=5)  # 500 ms pre-roll prevents clipping the first word ("Open...")
        block_size = max(160, int(round(use_sr * 0.1)))  # 100 ms blocks
        saw_speech = False
        last_speech = time.monotonic()
        started = time.monotonic()
        noise_samples: list[float] = []
        base_thresh = 0.010
        speech_thresh = base_thresh

        stream_kwargs = {
            "samplerate": use_sr,
            "channels": use_ch,
            "dtype": "int16",
            "blocksize": block_size,
        }
        if use_device is not None:
            stream_kwargs["device"] = use_device

        with sd.InputStream(**stream_kwargs) as stream:
            while not stop_event.is_set():
                data, _ = stream.read(block_size)
                chunk = data.copy()
                f32 = chunk.astype(np.float32) / 32768.0
                if f32.ndim == 2:
                    mono = f32.mean(axis=1)
                else:
                    mono = f32
                mono = mono - float(np.mean(mono))
                rms = float(np.sqrt(np.mean(mono ** 2)))
                if not saw_speech:
                    # Adapt threshold from early ambient blocks so fan/room hum doesn't trigger prematurely.
                    if len(noise_samples) < 3:
                        noise_samples.append(rms)
                        ambient = sorted(noise_samples)[len(noise_samples) // 2]
                        speech_thresh = max(base_thresh, min(0.035, ambient * 2.5))
                    else:
                        ambient = min(sorted(noise_samples)[len(noise_samples) // 2], rms)
                        noise_samples.append(rms)
                        if len(noise_samples) > 12:
                            noise_samples.pop(0)
                        speech_thresh = max(base_thresh, min(0.035, ambient * 2.5))
                if on_level is not None:
                    try:
                        # Scale typical laptop speech (0.005..0.08 RMS) nicely onto 0.0..1.0 meter
                        on_level(min(1.0, rms / 0.06), saw_speech)
                    except Exception:
                        pass
                now = time.monotonic()
                if not saw_speech:
                    pre_roll.append(chunk)
                    if rms > speech_thresh:
                        saw_speech = True
                        frames.extend(pre_roll)
                        pre_roll.clear()
                        last_speech = now
                    elif (now - started) > 9.0:
                        break
                else:
                    frames.append(chunk)
                    if (now - started) > MAX_RECORD_SECONDS:
                        break
                    if rms > speech_thresh:
                        last_speech = now
                    elif (now - last_speech) > 1.4:
                        break
        return frames, saw_speech, speech_thresh

    actual_sr = native_sr
    used_label = _dev_label
    try:
        frames, saw_speech, final_thresh = _capture(dev_idx, native_sr, cap_ch)
    except Exception as cap_exc:
        # Fallback cleanly to system default if WASAPI or selected mic rejects the stream config
        actual_sr = int(sd.query_devices(kind="input").get("default_samplerate") or 16000)
        used_label = f"fallback_default ({cap_exc})"
        frames, saw_speech, final_thresh = _capture(None, actual_sr, 1)

    if not frames or not saw_speech:
        _log_voice("capture_empty", device=used_label, sr=actual_sr, thresh=round(final_thresh, 4))
        return b""
    pcm_raw = np.concatenate(frames, axis=0)
    raw_f = pcm_raw.astype(np.float32) / 32768.0
    raw_rms = float(np.sqrt(np.mean(raw_f ** 2)))
    pcm_16k = _condition_audio_to_16k_pcm16(pcm_raw, src_sr=actual_sr, target_sr=sr)
    if not pcm_16k:
        return b""
    cond_f = np.frombuffer(pcm_16k, dtype=np.int16).astype(np.float32) / 32768.0
    _log_voice(
        "capture_ok",
        device=used_label,
        src_sr=actual_sr,
        dur_s=round(cond_f.size / float(sr), 2),
        thresh=round(final_thresh, 4),
        raw_rms=round(raw_rms, 4),
        cond_rms=round(float(np.sqrt(np.mean(cond_f ** 2))), 4),
        cond_peak=round(float(np.max(np.abs(cond_f))), 4),
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_16k)
    return buf.getvalue()


_ACTIVE_CONN_LOCK = threading.Lock()
_ACTIVE_CONN: dict = {"conn": None}


def _abort_active_http() -> None:
    with _ACTIVE_CONN_LOCK:
        conn = _ACTIVE_CONN.get("conn")
        _ACTIVE_CONN["conn"] = None
    if conn is not None:
        try:
            sock = getattr(conn, "sock", None)
            if sock is not None:
                sock.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def _http_post_json_or_raw(path: str, body: bytes, content_type: str, timeout: float) -> dict:
    parsed = urlparse(API_BASE)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 8000, timeout=timeout)
    with _ACTIVE_CONN_LOCK:
        _ACTIVE_CONN["conn"] = conn
    try:
        conn.request("POST", path, body=body, headers={"Content-Type": content_type})
        resp = conn.getresponse()
        raw = resp.read()
        return json.loads(raw.decode("utf-8"))
    finally:
        with _ACTIVE_CONN_LOCK:
            if _ACTIVE_CONN.get("conn") is conn:
                _ACTIVE_CONN["conn"] = None
        try:
            conn.close()
        except Exception:
            pass


def _post_multipart_wav(wav_bytes: bytes) -> dict:
    boundary = "----NexusMicBoundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="mic.wav"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8") + wav_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return _http_post_json_or_raw(
        "/api/voice/transcribe",
        body,
        f"multipart/form-data; boundary={boundary}",
        timeout=45.0,
    )


def _post_command(cmd: str, hwnd: Optional[int], title: str) -> dict:
    data = json.dumps({
        "command": cmd,
        "mode": "guide",
        "source": "desktop_mic",
        "active_hwnd": hwnd,
        "active_title": title,
    }).encode("utf-8")
    return _http_post_json_or_raw(
        "/api/settings/local-command",
        data,
        "application/json",
        timeout=90.0,
    )


def main() -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title("NEXUS Floating Controller")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    chroma = "#010203"
    root.configure(bg=chroma)
    if sys.platform == "win32":
        root.wm_attributes("-transparentcolor", chroma)

    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    x0, y0 = _load_pos(sw, sh)

    ui = {
        "state": "idle",
        "expanded": False,
        "anchor_right": x0 > (sw // 2),
        "mic_x": x0,
        "mic_y": y0,
        "collapse_after": None,
        "hover_target": "",
        "level": 0.0,
    }

    canvas = tk.Canvas(root, width=MIC_SIZE, height=MIC_SIZE, bg=chroma, highlightthickness=0, cursor="hand2")
    canvas.pack()

    def _hit_regions() -> dict:
        if not ui["expanded"]:
            return {"mic": (0, 0, MIC_SIZE, MIC_SIZE)}
        if ui["anchor_right"]:
            # [Close] [Dashboard] [Mic]
            return {
                "close": (8, 10, 8 + BTN_SIZE, 10 + BTN_SIZE),
                "dash": (52, 10, 52 + BTN_SIZE, 10 + BTN_SIZE),
                "mic": (96, 0, 96 + MIC_SIZE, MIC_SIZE),
            }
        # [Mic] [Dashboard] [Close]
        return {
            "mic": (0, 0, MIC_SIZE, MIC_SIZE),
            "dash": (64, 10, 64 + BTN_SIZE, 10 + BTN_SIZE),
            "close": (108, 10, 108 + BTN_SIZE, 10 + BTN_SIZE),
        }

    def _apply_geometry() -> None:
        mx, my = ui["mic_x"], ui["mic_y"]
        ui["anchor_right"] = mx > (sw // 2)
        if ui["expanded"]:
            win_x = mx - (PILL_W - MIC_SIZE) if ui["anchor_right"] else mx
            win_x = max(4, min(sw - PILL_W - 4, win_x))
            canvas.config(width=PILL_W, height=PILL_H)
            root.geometry(f"{PILL_W}x{PILL_H}+{win_x}+{my}")
        else:
            canvas.config(width=MIC_SIZE, height=MIC_SIZE)
            root.geometry(f"{MIC_SIZE}x{MIC_SIZE}+{mx}+{my}")

    def _draw() -> None:
        canvas.delete("all")
        state = ui["state"]
        regions = _hit_regions()
        if ui["expanded"]:
            # Subtle dark capsule backing
            x1, x2 = (2, PILL_W - 2)
            canvas.create_oval(x1, 4, x1 + 50, PILL_H - 4, fill="#111115", outline="#3f3f46", width=1.5)
            canvas.create_oval(x2 - 50, 4, x2, PILL_H - 4, fill="#111115", outline="#3f3f46", width=1.5)
            canvas.create_rectangle(x1 + 25, 4, x2 - 25, PILL_H - 4, fill="#111115", outline="")
            canvas.create_line(x1 + 25, 4, x2 - 25, 4, fill="#3f3f46", width=1.5)
            canvas.create_line(x1 + 25, PILL_H - 4, x2 - 25, PILL_H - 4, fill="#3f3f46", width=1.5)

            # Dashboard button (4-square grid glyph)
            dx1, dy1, dx2, dy2 = regions["dash"]
            d_fill = "#27272a" if ui["hover_target"] == "dash" else "#18181c"
            d_ring = "#f4f4f5" if ui["hover_target"] == "dash" else "#52525b"
            canvas.create_oval(dx1, dy1, dx2, dy2, fill=d_fill, outline=d_ring, width=1.5)
            cx, cy = (dx1 + dx2) // 2, (dy1 + dy2) // 2
            for ox, oy in ((-6, -6), (2, -6), (-6, 2), (2, 2)):
                canvas.create_rectangle(cx + ox, cy + oy, cx + ox + 4, cy + oy + 4, fill="#e4e4e7", outline="")

            # Close button (X glyph — full shutdown)
            kx1, ky1, kx2, ky2 = regions["close"]
            k_fill = "#7f1d1d" if ui["hover_target"] == "close" else "#18181c"
            k_ring = "#ef4444" if ui["hover_target"] == "close" else "#7f1d1d"
            canvas.create_oval(kx1, ky1, kx2, ky2, fill=k_fill, outline=k_ring, width=1.5)
            cx, cy = (kx1 + kx2) // 2, (ky1 + ky2) // 2
            canvas.create_line(cx - 5, cy - 5, cx + 5, cy + 5, fill="#fecaca", width=2.2)
            canvas.create_line(cx + 5, cy - 5, cx - 5, cy + 5, fill="#fecaca", width=2.2)

        # Primary Mic button (shows live RMS ring while listening, Stop square glyph while running)
        mx1, my1, mx2, my2 = regions["mic"]
        ring = "#dc2626" if state == "listening" else ("#ef4444" if state == "thinking" else "#52525b")
        fill = "#7f1d1d" if state in {"listening", "thinking"} else "#111115"
        ring_w = 2.5 + (3.0 * float(ui.get("level", 0.0))) if state == "listening" else 2.5
        canvas.create_oval(mx1 + 3, my1 + 3, mx2 - 3, my2 - 3, fill=fill, outline=ring, width=ring_w)
        if state == "listening":
            lvl = max(0.0, min(1.0, float(ui.get("level", 0.0))))
            if lvl > 0.04:
                extent = int(round(360.0 * lvl))
                canvas.create_arc(
                    mx1 + 1, my1 + 1, mx2 - 1, my2 - 1,
                    start=90, extent=-extent, style="arc", outline="#fca5a5", width=2.2,
                )
        ox = mx1
        if state == "thinking":
            canvas.create_rectangle(ox + 20, 20, ox + 38, 38, fill="#f4f4f5", outline="#fecaca", width=1.5)
        else:
            canvas.create_rectangle(ox + 24, 15, ox + 34, 31, fill="#f4f4f5", outline="#f4f4f5")
            canvas.create_oval(ox + 24, 13, ox + 34, 21, fill="#f4f4f5", outline="#f4f4f5")
            canvas.create_oval(ox + 24, 25, ox + 34, 33, fill="#f4f4f5", outline="#f4f4f5")
            canvas.create_arc(ox + 19, 21, ox + 39, 39, start=180, extent=180, style="arc", outline="#f4f4f5", width=2.2)
            canvas.create_line(ox + 29, 39, ox + 29, 44, fill="#f4f4f5", width=2.2)
            canvas.create_line(ox + 23, 44, ox + 35, 44, fill="#f4f4f5", width=2.2)

    _apply_geometry()
    _draw()

    # Apply WS_EX_NOACTIVATE + WS_EX_TOOLWINDOW + WDA_EXCLUDEFROMCAPTURE
    root.update_idletasks()
    if sys.platform == "win32":
        try:
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
            ex = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, ex | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            )
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        except Exception:
            pass

    toast_win: Optional[tk.Toplevel] = None
    toast_after_id: Optional[str] = None

    def _show_toast(msg: str, ms: int = 3800) -> None:
        """Show toast. ms=0 keeps toast visible while a task is actively running."""
        nonlocal toast_win, toast_after_id
        if toast_after_id:
            try:
                root.after_cancel(toast_after_id)
            except Exception:
                pass
            toast_after_id = None
        if toast_win is None or not toast_win.winfo_exists():
            toast_win = tk.Toplevel(root)
            toast_win.overrideredirect(True)
            toast_win.attributes("-topmost", True)
            toast_win.configure(bg="#111115")
            lbl = tk.Label(
                toast_win,
                text="",
                bg="#111115",
                fg="#f4f4f5",
                font=("Segoe UI", 9),
                padx=12,
                pady=6,
                wraplength=290,
                highlightthickness=1,
                highlightbackground="#dc2626",
            )
            lbl.pack()
            toast_win._lbl = lbl  # type: ignore[attr-defined]
        toast_win._lbl.config(text=msg[:240])  # type: ignore[attr-defined]
        toast_win.update_idletasks()
        bx, by = root.winfo_x(), root.winfo_y()
        bw = canvas.winfo_reqwidth()
        tw = toast_win.winfo_reqwidth()
        tx = max(10, bx - tw - 10 if bx > sw // 2 else bx + bw + 10)
        ty = max(10, by + 10)
        toast_win.geometry(f"+{tx}+{ty}")
        toast_win.deiconify()
        if ms > 0:
            toast_after_id = root.after(ms, lambda: toast_win.withdraw() if toast_win else None)

    busy = {"on": False}
    task_gen = {"id": 0}
    rec_stop = threading.Event()
    drag = {"moved": False, "sx": 0, "sy": 0, "mx": 0, "my": 0, "hit": ""}

    def _hit_test(x: int, y: int) -> str:
        for name, (x1, y1, x2, y2) in _hit_regions().items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
        return ""

    def _set_expanded(val: bool) -> None:
        if ui["collapse_after"]:
            try:
                root.after_cancel(ui["collapse_after"])
            except Exception:
                pass
            ui["collapse_after"] = None
        if ui["expanded"] == val:
            return
        ui["expanded"] = val
        ui["hover_target"] = ""
        _apply_geometry()
        _draw()

    last_warmup = {"ts": 0.0}

    def _on_enter(_ev) -> None:
        _set_expanded(True)
        now = time.monotonic()
        if now - last_warmup["ts"] > 45.0:
            last_warmup["ts"] = now
            threading.Thread(target=_warmup_whisper, daemon=True).start()

    def _on_leave(_ev) -> None:
        if ui["collapse_after"]:
            try:
                root.after_cancel(ui["collapse_after"])
            except Exception:
                pass
        ui["collapse_after"] = root.after(320, lambda: _set_expanded(False))

    def _on_motion(ev) -> None:
        if not ui["expanded"]:
            return
        target = _hit_test(ev.x, ev.y)
        if target != ui["hover_target"]:
            ui["hover_target"] = target
            _draw()

    def _level_meter_text(level: float, hearing: bool) -> str:
        bars = 8
        filled = max(0, min(bars, int(round(level * bars))))
        meter = "#" * filled + "-" * (bars - filled)
        tag = "Hearing speech" if hearing else "Listening..."
        return f"{tag}  [{meter}]\n(pause or tap Mic to run)"

    def _run_voice_cycle(target_hwnd: Optional[int], target_title: str, gen_id: int) -> None:
        last_level_ui = {"ts": 0.0}

        def _on_level(level: float, hearing: bool) -> None:
            if gen_id != task_gen["id"] or ui["state"] != "listening":
                return
            now = time.monotonic()
            if (now - last_level_ui["ts"]) < 0.09:
                return
            last_level_ui["ts"] = now
            ui["level"] = float(level)
            root.after(0, lambda lv=level, hr=hearing: (_draw(), _show_toast(_level_meter_text(lv, hr), ms=0)) if ui["state"] == "listening" and gen_id == task_gen["id"] else None)

        try:
            ui["state"] = "listening"
            ui["level"] = 0.0
            root.after(0, lambda: (_draw(), _show_toast(_level_meter_text(0.0, False), ms=0)))
            wav_bytes = _record_until_silence(rec_stop, on_level=_on_level)
            ui["level"] = 0.0
            if gen_id != task_gen["id"]:
                return
            if not wav_bytes:
                ui["state"] = "idle"
                root.after(0, lambda: (_draw(), _show_toast("No clear speech detected.", ms=2500)))
                return
            ui["state"] = "thinking"
            root.after(0, lambda: (_draw(), _show_toast("Transcribing... (tap Mic to stop)", ms=0)))
            stt = _post_multipart_wav(wav_bytes)
            if gen_id != task_gen["id"]:
                return
            text = (stt.get("text") or "").strip()
            _log_voice(
                "stt_result",
                ok=bool(stt.get("ok")),
                text=text,
                confidence=stt.get("confidence"),
                no_speech_prob=stt.get("no_speech_prob"),
                low_confidence=bool(stt.get("low_confidence")),
                engine=stt.get("engine"),
                latency_ms=stt.get("latency_ms"),
                note=stt.get("note", ""),
            )
            if not stt.get("ok") or not text:
                note = stt.get("note") or "Could not hear speech clearly."
                ui["state"] = "idle"
                root.after(0, lambda: (_draw(), _show_toast(note, ms=3400)))
                return
            if stt.get("low_confidence"):
                ui["state"] = "idle"
                root.after(
                    0,
                    lambda: (
                        _draw(),
                        _show_toast(f"Heard (low confidence): '{text}' — please repeat clearly.", ms=4800),
                    ),
                )
                return
            root.after(0, lambda tx=text: _show_toast(f"Heard: \"{tx}\"\nRunning... (tap Mic to stop)", ms=0))
            res = _post_command(text, target_hwnd, target_title)
            if gen_id != task_gen["id"]:
                return
            reply = str(res.get("reply") or "").strip()
            if not reply:
                reply = f"No action executed for '{text}'."
            prov = str(res.get("provider") or "")
            label = f"{reply}\n[{prov}]" if prov and prov not in {"local_action", "in_app"} else reply
            ui["state"] = "idle"
            root.after(0, lambda: (_draw(), _show_toast(label, ms=5200)))
        except Exception as exc:
            if gen_id != task_gen["id"]:
                return
            ui["state"] = "idle"
            ui["level"] = 0.0
            err_msg = str(exc)
            root.after(0, lambda msg=err_msg: (_draw(), _show_toast(f"Error: {msg}", ms=4500)))
        finally:
            if gen_id == task_gen["id"]:
                busy["on"] = False
                ui["level"] = 0.0
                rec_stop.clear()

    def _do_hide_pill() -> None:
        """Hide the floating mic pill while keeping Alt+Space and background models responsive."""
        _show_toast("Hiding mic — press Alt+Space anytime to reopen.", ms=0)
        root.after(120, root.destroy)

    def _do_close() -> None:
        _show_toast("Closing NEXUS & freeing VRAM...", ms=0)
        def _bg():
            _trigger_full_shutdown()
            root.after(150, root.destroy)
        threading.Thread(target=_bg, daemon=True).start()

    def _do_unload() -> None:
        _show_toast("Unloading AI models...", ms=0)
        def _bg():
            _unload_models()
            root.after(0, lambda: _show_toast("Models unloaded — 0 MB VRAM in use.", ms=3200))
        threading.Thread(target=_bg, daemon=True).start()

    def _on_press(ev) -> None:
        drag["moved"] = False
        drag["sx"] = ev.x_root
        drag["sy"] = ev.y_root
        drag["mx"] = ui["mic_x"]
        drag["my"] = ui["mic_y"]
        drag["hit"] = _hit_test(ev.x, ev.y)

    def _on_drag(ev) -> None:
        dx = ev.x_root - drag["sx"]
        dy = ev.y_root - drag["sy"]
        if abs(dx) > 4 or abs(dy) > 4:
            drag["moved"] = True
        ui["mic_x"] = max(4, min(sw - MIC_SIZE - 4, drag["mx"] + dx))
        ui["mic_y"] = max(4, min(sh - MIC_SIZE - 4, drag["my"] + dy))
        _apply_geometry()

    def _on_release(_ev) -> None:
        if drag["moved"]:
            _save_pos(ui["mic_x"], ui["mic_y"])
            return
        hit = drag["hit"]
        if hit == "dash":
            threading.Thread(target=_open_dashboard_window, daemon=True).start()
            return
        if hit == "close":
            _do_hide_pill()
            return
        if busy["on"]:
            if ui["state"] == "listening":
                rec_stop.set()
                return
            # Tap while executing/transcribing cancels the active HTTP socket & backend task immediately!
            task_gen["id"] += 1
            rec_stop.set()
            _abort_active_http()
            busy["on"] = False
            ui["state"] = "idle"
            _draw()
            _show_toast("Stopping active task...", ms=0)

            def _stop_bg() -> None:
                _stop_active_tasks()
                root.after(0, lambda: _show_toast("Stopped. Tap Mic anytime.", ms=2400))

            threading.Thread(target=_stop_bg, daemon=True).start()
            return
        target_hwnd, target_title = _foreground_info()
        task_gen["id"] += 1
        gen_id = task_gen["id"]
        busy["on"] = True
        rec_stop.clear()
        threading.Thread(target=_run_voice_cycle, args=(target_hwnd, target_title, gen_id), daemon=True).start()

    mic_menu = tk.Menu(root, tearoff=0, bg="#111115", fg="#f4f4f5", activebackground="#dc2626")

    def _select_mic(idx: Optional[int], name: str = "", hostapi: str = "") -> None:
        _save_mic_device(idx, name, hostapi)
        label = "Auto (WASAPI preferred)" if idx is None and not name else f"{name} ({hostapi})"
        _show_toast(f"Mic set to: {label}", ms=2800)

    def _rebuild_mic_menu() -> None:
        mic_menu.delete(0, "end")
        saved = _load_mic_device()
        is_auto = saved is None
        mic_menu.add_command(
            label=("✓ " if is_auto else "   ") + "Auto (WASAPI preferred)",
            command=lambda: _select_mic(None, "", ""),
        )
        mic_menu.add_separator()
        try:
            devices = _list_input_devices()
        except Exception:
            mic_menu.add_command(label="(Unable to list audio devices)", state="disabled")
            return
        for d in devices:
            selected = bool(
                saved
                and str(saved.get("name") or "").lower() == d["name"].lower()
                and (not saved.get("hostapi") or str(saved.get("hostapi")).lower() == d["hostapi"].lower())
            )
            short_name = d["name"][:40]
            label = f"{'✓ ' if selected else '   '}[{d['index']}] {short_name} — {d['hostapi']}, {d['samplerate']}Hz"
            mic_menu.add_command(
                label=label,
                command=lambda dev=d: _select_mic(dev["index"], dev["name"], dev["hostapi"]),
            )

    def _popup_menu(ev) -> None:
        _rebuild_mic_menu()
        menu.tk_popup(ev.x_root, ev.y_root)

    menu = tk.Menu(root, tearoff=0, bg="#111115", fg="#f4f4f5", activebackground="#dc2626")
    menu.add_command(label="Open Dashboard", command=lambda: threading.Thread(target=_open_dashboard_window, daemon=True).start())
    menu.add_cascade(label="Microphone Input", menu=mic_menu)
    menu.add_command(label="Unload AI Models (Free RAM/VRAM)", command=_do_unload)
    menu.add_command(
        label="Reset Corner Position",
        command=lambda: (
            ui.update({"mic_x": sw - 86, "mic_y": sh - 130}),
            _apply_geometry(),
            _save_pos(sw - 86, sh - 130),
        ),
    )
    menu.add_separator()
    menu.add_command(label="Hide Mic (Keep Alt+Space)", command=_do_hide_pill)
    menu.add_command(label="Quit NEXUS Completely", command=_do_close)

    canvas.bind("<Enter>", _on_enter)
    canvas.bind("<Leave>", _on_leave)
    canvas.bind("<Motion>", _on_motion)
    canvas.bind("<Button-1>", _on_press)
    canvas.bind("<B1-Motion>", _on_drag)
    canvas.bind("<ButtonRelease-1>", _on_release)
    canvas.bind("<Button-3>", _popup_menu)

    root.mainloop()


if __name__ == "__main__":
    main()
