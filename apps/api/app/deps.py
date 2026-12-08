from __future__ import annotations

from functools import lru_cache
from typing import Generator
from sqlmodel import Session

from app.approvals.service import ApprovalService
from app.connectors.registry import ConnectorRegistry
from app.core.config import Settings, get_settings
from app.core.security import SecretVault
from app.core.vault import VaultManager
from app.jobs.resume_builder import RoleResumeBuilder
from app.jobs.search_engine import JobSearchEngine
from app.llm.provider import LLMProvider
from app.models.db import create_db_engine
from app.rag.vector_store import LocalVectorStore
from app.sharing.composer import AchievementShareComposer


class AppContainer:
    """Dependency container wired around the single gitignored personal/ vault."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.vault = VaultManager(self.settings.resolve_vault_dir())
        self.secrets = SecretVault(self.vault.resolve_safe("secrets"))
        self.engine = create_db_engine(self.vault.db_path)
        self.vectors = LocalVectorStore(self.vault.vectors_dir)
        self.llm = LLMProvider(self.settings)
        self.connectors = ConnectorRegistry(self.secrets)
        self.approvals = ApprovalService(self.vault, self.connectors)
        self.job_search = JobSearchEngine(self.settings)
        self.resume_builder = RoleResumeBuilder(self.vault, self.llm)
        self.share_composer = AchievementShareComposer(self.vault, self.llm)

    def db_session(self) -> Generator[Session, None, None]:
        with Session(self.engine) as session:
            yield session


@lru_cache(maxsize=1)
def get_container() -> AppContainer:
    return AppContainer()


def get_session() -> Generator[Session, None, None]:
    yield from get_container().db_session()
