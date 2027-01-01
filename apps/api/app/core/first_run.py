from __future__ import annotations

"""
First-run portable hardware detection & model setup helper (Brother-driver-style setup).

- Detects RAM, optional NVIDIA GPU VRAM, Ollama availability, and local model readiness.
- Supports downloading the compact `nexus-action-1.5b` GGUF from a configured HTTPS URL
  (e.g., Hugging Face) directly into `<data_dir>/models/` with optional SHA-256 verification.
- Zero hardcoded personal paths, zero telemetry, zero required cloud accounts.
"""

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

from app.core.config import Settings, detect_hardware_profile


def _ollama_has_model(base_url: str, target_model: str) -> bool:
    try:
        r = httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=2.5)
        if r.status_code != 200:
            return False
        models = [str(m.get("name") or "") for m in (r.json().get("models") or [])]
        base_tag = target_model.split(":")[0]
        return any(m == target_model or m.startswith(f"{base_tag}:") for m in models)
    except Exception:
        return False


def get_setup_status(settings: Settings, data_dir: Path) -> Dict[str, Any]:
    hw = detect_hardware_profile()
    models_dir = data_dir / "models"
    local_ggufs = sorted(p.name for p in models_dir.glob("*.gguf")) if models_dir.exists() else []
    ollama_bin = shutil.which("ollama")
    target_model = (settings.nexus_action_model or settings.ollama_model or "nexus-action:latest").strip()
    ollama_model_ok = _ollama_has_model(settings.ollama_base_url, target_model)
    model_ready = bool(ollama_model_ok or local_ggufs)
    return {
        "hardware": hw,
        "data_dir": str(data_dir),
        "ollama_installed": ollama_bin is not None,
        "ollama_model_ready": ollama_model_ok,
        "target_model": target_model,
        "local_ggufs": local_ggufs,
        "model_ready": model_ready,
        "download_url_configured": bool((settings.nexus_model_download_url or "").strip()),
        "needs_first_run_setup": not model_ready,
    }


def download_and_register_model(
    *,
    download_url: str,
    dest_dir: Path,
    filename: str = "nexus-action-1.5b-Q4_K_M.gguf",
    expected_sha256: str = "",
    ollama_tag: str = "nexus-action:latest",
) -> Dict[str, Any]:
    """Download a GGUF over HTTPS, verify optional SHA-256, and register with Ollama if present."""
    url = (download_url or "").strip()
    if not url.startswith("https://"):
        return {"ok": False, "error": "Model download URL must use https://"}
    if not url.split("?", 1)[0].lower().endswith(".gguf"):
        return {"ok": False, "error": "Model download URL must end with .gguf"}
    safe_name = Path(filename).name
    if not safe_name.endswith(".gguf"):
        return {"ok": False, "error": "Model file must end with .gguf"}

    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_dir / f"{safe_name}.part"
    final_path = dest_dir / safe_name

    sha = hashlib.sha256()
    total_bytes = 0
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=180.0) as resp:
            resp.raise_for_status()
            with tmp_path.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    sha.update(chunk)
                    total_bytes += len(chunk)
    except Exception as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        return {"ok": False, "error": f"Download failed: {exc}"}

    digest = sha.hexdigest()
    exp = (expected_sha256 or "").strip().lower()
    if exp and digest.lower() != exp:
        tmp_path.unlink(missing_ok=True)
        return {"ok": False, "error": f"SHA-256 mismatch (got {digest[:12]}, expected {exp[:12]})."}

    tmp_path.replace(final_path)

    ollama_registered = False
    ollama_bin = shutil.which("ollama")
    if ollama_bin:
        modelfile = dest_dir / f"Modelfile.{Path(safe_name).stem}"
        modelfile.write_text(
            f"FROM {final_path}\n"
            "PARAMETER temperature 0.0\n"
            "PARAMETER num_ctx 2048\n",
            encoding="utf-8",
        )
        try:
            proc = subprocess.run(
                [ollama_bin, "create", ollama_tag, "-f", str(modelfile)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            ollama_registered = proc.returncode == 0
        except Exception:
            ollama_registered = False

    return {
        "ok": True,
        "file_path": str(final_path),
        "bytes": total_bytes,
        "sha256": digest,
        "ollama_registered": ollama_registered,
        "ollama_tag": ollama_tag if ollama_registered else "",
    }
