"""
NEXUS Windows Desktop App Launcher — Master Switch Edition.

Owns the entire local runtime lifetime:
- Single-instance Windows mutex (prevents duplicate zombie backends)
- Named Windows event (Local\\NEXUS_Desktop_Ensure) so re-opening the shortcut
  while already running automatically ensures the backend and Ollama are healthy
- Windows Job Object (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE) guarantees zero orphaned
  Ollama, FastAPI, or Rust processes when NEXUS Desktop closes or crashes
- Starts FastAPI immediately and `ollama serve` in parallel (no 15s GPU-scan block)
- Self-healing watchdog restarts FastAPI or Ollama if either exits unexpectedly
- Separate logs: launcher.log, backend.log, ollama.log
- Serves both NEXUS Desktop (/) and thin NEXUS Mobile PWA (/mobile)
- On Quit: unloads loaded Ollama model(s) immediately (keep_alive: 0) to free 100%
  VRAM/RAM, terminates managed Ollama + FastAPI, and closes the Job Object
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
API_DIR = REPO_ROOT / "apps" / "api"
VENV_PY = API_DIR / ".venv" / "Scripts" / "python.exe"
LOG_DIR = REPO_ROOT / "personal" / "logs"
LOG_FILE = LOG_DIR / "launcher.log"
BACKEND_LOG_FILE = LOG_DIR / "backend.log"
OLLAMA_LOG_FILE = LOG_DIR / "ollama.log"
ENV_LOCAL = REPO_ROOT / "personal" / "secrets" / ".env.local"
MUTEX_NAME = "Local\\NEXUS_Desktop_Master"
ENSURE_EVENT_NAME = "Local\\NEXUS_Desktop_Ensure"
QUIT_EVENT_NAME = "Local\\NEXUS_Desktop_Quit"
_LOG_LOCK = threading.Lock()


def _log(msg: str) -> None:
    try:
        with _LOG_LOCK:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _load_env_local() -> None:
    if not ENV_LOCAL.exists():
        return
    try:
        for raw in ENV_LOCAL.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception as exc:
        _log(f"env_local_load_error: {exc}")


_load_env_local()


def _get_api_host() -> str:
    # Bind to 127.0.0.1 by default; set NEXUS_API_HOST=0.0.0.0 in personal/secrets/.env.local for LAN phone access
    return (os.environ.get("NEXUS_API_HOST") or "127.0.0.1").strip()


def _get_api_port() -> int:
    try:
        return int(os.environ.get("NEXUS_API_PORT", "8000"))
    except ValueError:
        return 8000


APP_PORT = _get_api_port()
APP_URL = f"http://127.0.0.1:{APP_PORT}"
OLLAMA_URL = (os.environ.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")

VK_SPACE = 0x20
HOTKEY_ID = 0x4E58  # 'NX'
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JobObjectExtendedLimitInformation = 9
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0x00000000

if sys.platform == "win32":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
    _k32.CreateJobObjectW.restype = wt.HANDLE
    _k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
    _k32.SetInformationJobObject.restype = wt.BOOL
    _k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    _k32.AssignProcessToJobObject.restype = wt.BOOL
    _k32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    _k32.CreateMutexW.restype = wt.HANDLE
    _k32.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    _k32.CreateEventW.restype = wt.HANDLE
    _k32.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    _k32.OpenEventW.restype = wt.HANDLE
    _k32.SetEvent.argtypes = [wt.HANDLE]
    _k32.SetEvent.restype = wt.BOOL
    _k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    _k32.WaitForSingleObject.restype = wt.DWORD
    _k32.CloseHandle.argtypes = [wt.HANDLE]
    _k32.CloseHandle.restype = wt.BOOL
else:
    _k32 = None


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _WindowsJobObject:
    """Ensures every child process exits automatically when NEXUS Desktop quits."""

    def __init__(self) -> None:
        self.handle = None
        if sys.platform != "win32" or _k32 is None:
            return
        h = _k32.CreateJobObjectW(None, None)
        if not h:
            return
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = _k32.SetInformationJobObject(
            h,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if ok:
            self.handle = h
        else:
            _k32.CloseHandle(h)

    def attach(self, proc: Optional[subprocess.Popen]) -> None:
        if not self.handle or proc is None or sys.platform != "win32" or _k32 is None:
            return
        try:
            if not _k32.AssignProcessToJobObject(self.handle, wt.HANDLE(int(proc._handle))):
                _log(f"job_assign_failed: pid={proc.pid} err={ctypes.get_last_error()}")
        except Exception as exc:
            _log(f"job_assign_exception: {exc}")

    def close(self) -> None:
        if self.handle and sys.platform == "win32" and _k32 is not None:
            _k32.CloseHandle(self.handle)
            self.handle = None


def _acquire_single_instance_mutex():
    if sys.platform != "win32" or _k32 is None:
        return object()
    handle = _k32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        _k32.CloseHandle(handle)
        return None
    return handle


def _create_ensure_event():
    if sys.platform != "win32" or _k32 is None:
        return None
    return _k32.CreateEventW(None, False, False, ENSURE_EVENT_NAME)


def _create_quit_event():
    if sys.platform != "win32" or _k32 is None:
        return None
    return _k32.CreateEventW(None, True, False, QUIT_EVENT_NAME)


def _signal_ensure_event() -> bool:
    if sys.platform != "win32" or _k32 is None:
        return False
    h = _k32.OpenEventW(EVENT_MODIFY_STATE, False, ENSURE_EVENT_NAME)
    if not h:
        return False
    try:
        return bool(_k32.SetEvent(h))
    finally:
        _k32.CloseHandle(h)


def _make_tray_icon() -> Image.Image:
    """Matte carbon-black + crimson-red tray icon matching the NEXUS theme."""
    img = Image.new("RGBA", (64, 64), (7, 7, 9, 255))
    d = ImageDraw.Draw(img)
    d.ellipse([6, 6, 58, 58], outline=(220, 38, 38, 255), width=4)
    d.ellipse([19, 19, 45, 45], fill=(153, 27, 27, 255))
    d.ellipse([26, 26, 38, 38], fill=(244, 244, 245, 255))
    return img


def _http_ok(url: str, timeout: float = 1.2) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def _find_ollama() -> Optional[str]:
    found = shutil.which("ollama")
    if found:
        return found
    candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(candidate) if candidate.exists() else None


def _open_log(path: Path):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    return path.open("a", encoding="utf-8")


def _wait_http_ok(
    url: str,
    timeout_sec: float,
    proc: Optional[subprocess.Popen] = None,
    poll_interval: float = 0.2,
    req_timeout: float = 0.8,
) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _http_ok(url, timeout=req_timeout):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(poll_interval)
    return _http_ok(url, timeout=req_timeout)


def _start_ollama(job: Optional[_WindowsJobObject], wait_ready: bool = True) -> Optional[subprocess.Popen]:
    if _http_ok(f"{OLLAMA_URL}/api/tags"):
        return None
    exe = _find_ollama()
    if not exe:
        _log("ollama_not_found")
        return None
    env = os.environ.copy()
    env.setdefault("OLLAMA_HOST", "127.0.0.1:11434")
    env.setdefault("OLLAMA_MAX_LOADED_MODELS", "1")
    env.setdefault("OLLAMA_KEEP_ALIVE", "2m")
    env.setdefault("OLLAMA_NUM_PARALLEL", "1")
    env.setdefault("OLLAMA_FLASH_ATTENTION", "1")
    env.setdefault("OLLAMA_KV_CACHE_TYPE", "q8_0")
    env.setdefault("OLLAMA_NO_CLOUD", "1")
    creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    _log("starting ollama serve")
    log_fh = _open_log(OLLAMA_LOG_FILE)
    try:
        proc = subprocess.Popen(
            [exe, "serve"],
            env=env,
            stdout=log_fh,
            stderr=log_fh,
            creationflags=creation,
        )
    finally:
        log_fh.close()
    if job is not None:
        job.attach(proc)
    if wait_ready:
        ready = _wait_http_ok(f"{OLLAMA_URL}/api/tags", timeout_sec=30.0, proc=proc)
        _log(f"ollama ready={ready} pid={proc.pid} rc={proc.poll()}")
    return proc


def _start_backend(job: Optional[_WindowsJobObject], wait_ready: bool = True) -> Optional[subprocess.Popen]:
    if _http_ok(f"{APP_URL}/api/health"):
        return None
    py = str(VENV_PY if VENV_PY.exists() else sys.executable)
    creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    host = _get_api_host()
    port = str(APP_PORT)
    _log(f"starting uvicorn host={host} port={port}")
    log_fh = _open_log(BACKEND_LOG_FILE)
    try:
        proc = subprocess.Popen(
            [py, "-m", "uvicorn", "app.main:app", "--host", host, "--port", port],
            cwd=str(API_DIR),
            env=env,
            stdout=log_fh,
            stderr=log_fh,
            creationflags=creation,
        )
    finally:
        log_fh.close()
    if job is not None:
        job.attach(proc)
    if wait_ready:
        ready = _wait_http_ok(f"{APP_URL}/api/health", timeout_sec=25.0, proc=proc)
        _log(f"backend ready={ready} pid={proc.pid} rc={proc.poll()}")
    return proc


def _unload_ollama_models() -> None:
    """Flush loaded model(s) immediately via Desktop API or directly against Ollama."""
    try:
        req = urllib.request.Request(f"{APP_URL}/api/mobile/internal/unload-model", method="POST")
        urllib.request.urlopen(req, timeout=3.0)
        return
    except Exception:
        pass
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/ps", timeout=2.0) as r:
            models = [m.get("name") for m in json.loads(r.read().decode("utf-8")).get("models", []) if m.get("name")]
        for name in models:
            data = json.dumps({"model": name, "keep_alive": 0, "prompt": ""}).encode("utf-8")
            req = urllib.request.Request(
                f"{OLLAMA_URL}/api/generate",
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=3.0)
    except Exception:
        pass


def _start_floating_mic(job: _WindowsJobObject) -> Optional[subprocess.Popen]:
    mic_script = REPO_ROOT / "apps" / "desktop" / "floating_mic.pyw"
    if not mic_script.exists():
        return None
    pyw = API_DIR / ".venv" / "Scripts" / "pythonw.exe"
    exe = str(pyw if pyw.exists() else sys.executable)
    _log("starting floating_mic.pyw overlay")
    proc = subprocess.Popen(
        [exe, str(mic_script)],
        cwd=str(REPO_ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    job.attach(proc)
    return proc


def _open_app_window(url: str = APP_URL, job: Optional[_WindowsJobObject] = None) -> None:
    """Open or focus the native NEXUS desktop app window (WebView2, never a browser)."""
    win_script = REPO_ROOT / "apps" / "desktop" / "nexus_window.pyw"
    if win_script.exists():
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
            except Exception:
                pass
        pyw = API_DIR / ".venv" / "Scripts" / "pythonw.exe"
        exe = str(pyw if pyw.exists() else sys.executable)
        proc = subprocess.Popen(
            [exe, str(win_script), url],
            cwd=str(REPO_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if job is not None:
            job.attach(proc)
        return
    _log(f"native_window_script_missing: {win_script}")


def _panic_revoke() -> None:
    try:
        req = urllib.request.Request(f"{APP_URL}/api/accounts/panic-revoke", method="POST")
        urllib.request.urlopen(req, timeout=3)
    except Exception:
        pass


def _hotkey_listener(stop_event: threading.Event, on_summon) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    user32.RegisterHotKey.restype = wt.BOOL
    user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wt.BOOL
    user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    user32.PeekMessageW.restype = wt.BOOL

    if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_ALT | MOD_NOREPEAT, VK_SPACE):
        err = ctypes.get_last_error()
        _log(f"hotkey_register_failed: Alt+Space err={err}")
        return
    _log("hotkey_registered: Alt+Space")
    try:
        msg = wt.MSG()
        last_fire = 0.0
        while not stop_event.is_set():
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    now = time.monotonic()
                    if now - last_fire < 0.35:
                        continue
                    last_fire = now
                    _log("hotkey_triggered: Alt+Space")
                    threading.Thread(target=on_summon, daemon=True).start()
            time.sleep(0.05)
    finally:
        user32.UnregisterHotKey(None, HOTKEY_ID)
        _log("hotkey_unregistered: Alt+Space")


def _is_port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _handle_already_running() -> None:
    """When shortcut is re-opened while NEXUS is running, ensure the server is alive."""
    if _http_ok(f"{APP_URL}/api/health"):
        _open_app_window(APP_URL)
        return
    _log("already_running_but_backend_unhealthy: signaling master launcher")
    signaled = _signal_ensure_event()
    wait_sec = 18.0 if signaled else 2.5
    if _wait_http_ok(f"{APP_URL}/api/health", timeout_sec=wait_sec):
        _open_app_window(APP_URL)
        return
    # Avoid racing another uvicorn process if the port is already bound & initializing.
    if _is_port_listening(APP_PORT):
        _log("port_already_listening_waiting_for_health")
        _wait_http_ok(f"{APP_URL}/api/health", timeout_sec=10.0)
        _open_app_window(APP_URL)
        return
    # Fallback: an older launcher instance may hold the mutex without the ensure-event listener.
    # Spawn backend directly (detached, lazy Ollama stays asleep until System 2 is needed).
    _log("fallback_starting_backend_directly")
    _start_backend(None, wait_ready=True)
    _open_app_window(APP_URL)


def main() -> None:
    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        _handle_already_running()
        return

    ensure_event = _create_ensure_event()
    quit_event = _create_quit_event()
    job = _WindowsJobObject()
    stop_event = threading.Event()
    proc_lock = threading.Lock()
    procs: dict[str, Optional[subprocess.Popen]] = {
        "ollama": None,
        "backend": None,
        "mic": None,
    }

    def _ensure_backend(wait_ready: bool = True) -> Optional[subprocess.Popen]:
        if stop_event.is_set():
            return None
        with proc_lock:
            if stop_event.is_set():
                return None
            cur = procs["backend"]
            if cur is not None and cur.poll() is None:
                if _http_ok(f"{APP_URL}/api/health", timeout=2.0):
                    return cur
                # Give a newly starting process a moment; terminate if genuinely wedged.
                if wait_ready and _wait_http_ok(f"{APP_URL}/api/health", timeout_sec=10.0, proc=cur):
                    return cur
                if cur.poll() is None:
                    _log(f"backend_wedged_terminating pid={cur.pid}")
                    try:
                        cur.terminate()
                        cur.wait(timeout=3.0)
                    except Exception:
                        try:
                            cur.kill()
                        except Exception:
                            pass
            proc = _start_backend(job, wait_ready=wait_ready)
            procs["backend"] = proc
            return proc

    def _ensure_floating_mic() -> None:
        if stop_event.is_set():
            return
        with proc_lock:
            if stop_event.is_set():
                return
            cur = procs.get("mic")
            if cur is None or cur.poll() is not None:
                procs["mic"] = _start_floating_mic(job)

    hotkey_only = any(arg in {"--background", "--hotkey", "--tray"} for arg in sys.argv[1:])
    summon_lock = threading.Lock()

    def _summon_nexus() -> None:
        if not summon_lock.acquire(blocking=False):
            return
        try:
            _ensure_floating_mic()
            _ensure_backend(wait_ready=True)
            _open_app_window(f"{APP_URL}/?summon=1", job=job)
        except Exception as exc:
            _log(f"summon_error: {exc}")
        finally:
            summon_lock.release()

    def _watchdog() -> None:
        consecutive_failures = 0
        while not stop_event.is_set():
            triggered = False
            if sys.platform == "win32" and ensure_event and _k32 is not None:
                rc = _k32.WaitForSingleObject(ensure_event, 10000)
                if stop_event.is_set():
                    break
                if rc == WAIT_OBJECT_0:
                    triggered = True
                    _log("watchdog_triggered_by_shortcut")
            else:
                if stop_event.wait(10.0):
                    break
            if hotkey_only and not triggered:
                with proc_lock:
                    started = procs["backend"] is not None
                if not started:
                    continue
            try:
                if _http_ok(f"{APP_URL}/api/health", timeout=4.0):
                    consecutive_failures = 0
                else:
                    consecutive_failures += 1
                    if triggered or consecutive_failures >= 3:
                        _log(f"watchdog_restarting_backend (failures={consecutive_failures})")
                        consecutive_failures = 0
                        _ensure_backend(wait_ready=True)
            except Exception as exc:
                _log(f"watchdog_error: {exc}")

    # Zero-Idle-VRAM Mode: Do NOT launch `ollama serve` at boot!
    # FastAPI launches Ollama lazily on demand only when a System 2 command actually runs.
    if hotkey_only:
        _log("starting_hotkey_daemon_alt_space")
        _ensure_floating_mic()
    else:
        _log("starting_lightweight_shell_0mb_vram")
        _ensure_backend(wait_ready=True)
        _ensure_floating_mic()
        _open_app_window(f"{APP_URL}/?view=dashboard", job=job)

    hk_thread = threading.Thread(target=_hotkey_listener, args=(stop_event, _summon_nexus), daemon=True)
    hk_thread.start()
    wd_thread = threading.Thread(target=_watchdog, daemon=True)
    wd_thread.start()

    def _shutdown_all() -> None:
        if stop_event.is_set():
            return
        stop_event.set()
        _log("master_shutdown_all")
        if sys.platform == "win32" and _k32 is not None:
            if ensure_event:
                _k32.SetEvent(ensure_event)
            if quit_event:
                _k32.SetEvent(quit_event)
        _unload_ollama_models()
        with proc_lock:
            targets = (procs.get("mic"), procs.get("backend"), procs.get("ollama"))
        for proc in targets:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        job.close()
        if sys.platform == "win32" and _k32 is not None:
            for h in (ensure_event, quit_event, mutex):
                if h:
                    try:
                        _k32.CloseHandle(h)
                    except Exception:
                        pass

    try:
        import pystray

        def on_open(_icon, _item):
            _ensure_floating_mic()
            _ensure_backend(wait_ready=True)
            _open_app_window(f"{APP_URL}/?view=dashboard", job=job)

        def on_pill(_icon, _item):
            _ensure_floating_mic()
            _ensure_backend(wait_ready=True)
            _open_app_window(f"{APP_URL}/?summon=1", job=job)

        def on_mic_overlay(_icon, _item):
            _ensure_floating_mic()

        def on_mobile(_icon, _item):
            _ensure_backend(wait_ready=True)
            ip = _detect_lan_ip()
            _open_app_window(f"http://{ip}:{APP_PORT}/mobile")

        def on_unload(_icon, _item):
            try:
                req = urllib.request.Request(f"{APP_URL}/api/settings/hardware/unload", method="POST")
                urllib.request.urlopen(req, timeout=5)
            except Exception:
                _unload_ollama_models()

        def on_panic(_icon, _item):
            _panic_revoke()

        def on_quit(icon, _item):
            _shutdown_all()
            icon.stop()

        menu = pystray.Menu(
            pystray.MenuItem("Open NEXUS Dashboard", on_open, default=True),
            pystray.MenuItem("Summon NEXUS Voice (Alt+Space)", on_pill),
            pystray.MenuItem("Show Floating Mic Overlay", on_mic_overlay),
            pystray.MenuItem("Unload AI Models (Free RAM/VRAM)", on_unload),
            pystray.MenuItem("Preview NEXUS Mobile Remote", on_mobile),
            pystray.MenuItem("Panic Revoke All Accounts", on_panic),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Close NEXUS (Unload & Stop All)", on_quit),
        )
        icon = pystray.Icon("NEXUS", _make_tray_icon(), "NEXUS Desktop — Master Switch (0 MB Idle)", menu)

        def _quit_watcher() -> None:
            while not stop_event.is_set():
                if sys.platform == "win32" and quit_event and _k32 is not None:
                    rc = _k32.WaitForSingleObject(quit_event, 500)
                    if rc == WAIT_OBJECT_0 and not stop_event.is_set():
                        _log("quit_event_received_from_floating_mic")
                        _shutdown_all()
                        try:
                            icon.stop()
                        except Exception:
                            pass
                        break
                else:
                    time.sleep(0.5)

        threading.Thread(target=_quit_watcher, daemon=True).start()
        icon.run()
    except ImportError:
        try:
            while not stop_event.is_set():
                if sys.platform == "win32" and quit_event and _k32 is not None:
                    if _k32.WaitForSingleObject(quit_event, 500) == WAIT_OBJECT_0:
                        break
                else:
                    time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            _shutdown_all()


if __name__ == "__main__":
    main()
