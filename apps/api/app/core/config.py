from __future__ import annotations

import os
from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


def find_repo_root() -> Path:
    """Locate the NexusOS repository root directory."""
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "NEXUS_Project_Requirements.md").exists() or (parent / ".git").exists():
            return parent
    return Path.cwd()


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

    nexus_data_dir: str = "./personal"
    nexus_llm_provider: str = "auto"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"

    tavily_api_key: str = ""
    serper_api_key: str = ""

    github_client_id: str = ""
    github_client_secret: str = ""
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    x_client_id: str = ""
    x_client_secret: str = ""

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
