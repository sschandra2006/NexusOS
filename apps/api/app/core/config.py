from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List
from pydantic_settings import BaseSettings, SettingsConfigDict


def find_repo_root() -> Path:
    """Locate the NexusOS repository root directory (works in source & PyInstaller frozen builds)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "NEXUS_Project_Requirements.md").exists() or (parent / ".git").exists():
            return parent
    return Path.cwd()


def default_data_dir() -> str:
    """Use %LOCALAPPDATA%/NexusOS when packaged, or ./personal during local development."""
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return str(Path(base) / "NexusOS")
    return "./personal"


def detect_hardware_profile() -> Dict[str, Any]:
    """Auto-detect system RAM and optional NVIDIA GPU VRAM to pick a safe portable profile."""
    ram_gb = 0.0
    if sys.platform == "win32":
        try:
            class _MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            ms = _MEMSTAT()
            ms.dwLength = ctypes.sizeof(ms)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                ram_gb = round(ms.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass

    gpu_name = ""
    gpu_vram_mib = 0
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            proc = subprocess.run(
                [smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            line = (proc.stdout or "").strip().splitlines()[0] if proc.stdout else ""
            if "," in line:
                g_name, g_mem = line.rsplit(",", 1)
                gpu_name = g_name.strip()
                gpu_vram_mib = int(float(g_mem.strip()))
        except Exception:
            pass

    if gpu_vram_mib >= 6000:
        tier, num_ctx, max_vram, rec_model = "gpu_high", 4096, min(6144, gpu_vram_mib // 2), "nexus-action:1.5b-r5"
    elif gpu_vram_mib >= 2000:
        tier, num_ctx, max_vram, rec_model = "gpu_compact", 2048, max(1024, gpu_vram_mib // 2), "nexus-action:1.5b-r5"
    else:
        tier, num_ctx, max_vram, rec_model = "cpu_only", 2048, 0, "nexus-action:1.5b-r5"

    return {
        "ram_gb": ram_gb,
        "gpu_name": gpu_name,
        "gpu_vram_mib": gpu_vram_mib,
        "profile_tier": tier,
        "recommended_num_ctx": num_ctx,
        "recommended_max_vram_mib": max_vram,
        "recommended_model": rec_model,
    }


REPO_ROOT = find_repo_root()


def _load_vault_env(data_dir: Path) -> None:
    """Load key=value pairs from personal/secrets/.env.local if present."""
    env_file = data_dir / "secrets" / ".env.local"
    if not env_file.exists():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


class Settings(BaseSettings):
    """Application settings resolved cleanly around the single personal vault."""

    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    nexus_data_dir: str = default_data_dir()
    nexus_llm_provider: str = "auto"
    nexus_strict_gemini: bool = False
    nexus_use_keyring: bool = True

    # Remote access & authentication (leave blank for localhost-only dev mode)
    nexus_remote_token: str = ""

    # Cloud Store-and-Forward Mobile Relay (outbound-only HTTPS pull; zero open ports)
    nexus_relay_url: str = ""
    nexus_relay_token: str = ""
    nexus_relay_poll_sec: int = 20
    nexus_relay_stale_gui_sec: int = 1800
    nexus_relay_require_e2ee: bool = False
    nexus_remote_agy_allow_edits: bool = False
    nexus_remote_agy_mode: str = "ui_first"  # ui_first | headless_only
    nexus_remote_agy_timeout_sec: int = 180
    nexus_pdf_delivery_mode: str = "whatsapp_first"  # whatsapp_first | relay_only | direct_only
    nexus_whatsapp_self_chat: str = "Message yourself"
    nexus_chrome_profile: str = "nexus_chrome"
    nexus_chrome_profile_dir: str = ""
    nexus_mobile_share_roots: str = ""
    nexus_mdns_enabled: bool = True

    # Lazy hardware auto-unload timeouts (0 MB idle VRAM goal)
    nexus_whisper_idle_unload_sec: int = 300
    nexus_ollama_idle_stop_sec: int = 600

    # Safe desktop automation limits (from Founder Labs Skydive alternative spec)
    nexus_desktop_max_steps: int = 10
    nexus_desktop_max_unchanged: int = 2
    nexus_desktop_timeout_sec: int = 120
    nexus_artifact_retention_days: int = 7
    nexus_approval_ttl_sec: int = 300

    # Background scheduler toggle
    nexus_scheduler_enabled: bool = True

    # Model Providers
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_live_model: str = "gemini-4-live"
    nexus_live_voice: str = "Kore"
    nexus_live_fps: float = 1.0
    nexus_live_thinking_level: str = "minimal"

    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = ""

    # Optional MeshPool OpenAI-compatible distributed pool (e.g. http://localhost:8080/v1)
    meshpool_enabled: bool = False
    meshpool_base_url: str = "http://localhost:8080/v1"
    meshpool_api_key: str = ""
    meshpool_model: str = ""

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "nexus-action:1.5b-r5"
    nexus_action_model: str = "nexus-action:1.5b-r5"
    nexus_dispatcher_enabled: bool = True
    ollama_vision_model: str = ""
    ollama_num_ctx: int = 2048
    ollama_num_gpu: int = -1  # -1 = auto (1.5B fits ~1.2 GB VRAM); set e.g. 22 to cap 3B under ~1.6 GB VRAM
    ollama_keep_alive: str = "2m"
    nexus_max_vram_mib: int = 2048  # Half-VRAM target budget (auto-scaled by detect_hardware_profile())
    nexus_model_download_url: str = ""  # Optional Hugging Face GGUF URL for first-run setup
    nexus_model_sha256: str = ""  # Optional expected SHA-256 for downloaded GGUF verification

    # Opt-in llama.cpp (`llama-server`, sm_86-tuned 4 GB VRAM backend; dormant unless NEXUS_LLM_PROVIDER=llamacpp)
    llamacpp_bin: str = ""
    llamacpp_model_path: str = ""
    llamacpp_base_url: str = "http://127.0.0.1:8081"
    llamacpp_num_ctx: int = 2048
    llamacpp_gpu_layers: int = 99
    llamacpp_flash_attn: bool = True
    llamacpp_batch_size: int = 512
    llamacpp_ubatch_size: int = 256
    llamacpp_cache_k: str = "q4_0"
    llamacpp_cache_v: str = "q8_0"
    llamacpp_slot_save_dir: str = ""
    llamacpp_idle_stop_sec: int = 600

    # Optional headless Groq Free Tier (stays dormant unless GROQ_API_KEY is set; auto-falls back to local on 429/offline)
    groq_api_key: str = ""
    groq_stt_model: str = "whisper-large-v3-turbo"
    groq_llm_model: str = "qwen/qwen3.8-27b"
    groq_fallback_llm_model: str = "openai/gpt-oss-20b"

    # General-purpose local agent & voice settings (English-only, 0 MB STT/Stage-1 VRAM)
    nexus_agent_loop_enabled: bool = True
    nexus_whisper_model: str = "base"
    nexus_stt_engine: str = "auto"  # auto | parakeet | moonshine | whisper
    nexus_stt_model_dir: str = ""
    nexus_voice_log: bool = False
    nexus_cdp_port: int = 9222

    # Optional Obscura Browser (read-only research_fetch tool; zero replacement of interactive Chrome CDP)
    obscura_bin: str = ""
    obscura_timeout_sec: int = 12
    obscura_max_chars: int = 2200

    # Dual-process decision layer (Laya System 1 + optional MiniLM ONNX Stage-1 + Attention context budget)
    nexus_enable_laya: bool = False
    nexus_enable_minilm_router: bool = False
    nexus_minilm_onnx_path: str = ""
    nexus_decision_context_budget: int = 1200

    tavily_api_key: str = ""
    serper_api_key: str = ""

    # OAuth / Platform App Credentials
    github_client_id: str = ""
    github_client_secret: str = ""
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://127.0.0.1:8000/api/accounts/oauth/callback/google"
    x_client_id: str = ""
    x_client_secret: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""

    # Optional native Rust policy binary path (auto-detected if compiled)
    nexus_policy_bin: str = ""

    nexus_api_host: str = "127.0.0.1"
    nexus_api_port: int = 8000
    nexus_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    def resolve_vault_dir(self) -> Path:
        raw = Path(self.nexus_data_dir)
        if not raw.is_absolute():
            raw = (REPO_ROOT / raw).resolve()
        return raw

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.nexus_cors_origins.split(",") if o.strip()]


def get_settings() -> Settings:
    initial = Settings()
    vault_dir = initial.resolve_vault_dir()
    _load_vault_env(vault_dir)
    return Settings()
