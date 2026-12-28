from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Generator
from sqlmodel import Session

from app.agent.browser_engine import BrowserEngine
from app.agent.desktop_engine import DesktopUIEngine
from app.agent.loop import AgentLoop
from app.approvals.service import ApprovalService
from app.browser.session_manager import BrowserSessionManager
from app.connectors.registry import ConnectorRegistry
from app.core.config import Settings, get_settings
from app.core.orchestrator import CommandOrchestrator
from app.core.security import SecretVault
from app.core.vault import VaultManager
from app.decision import DecisionHarness, LayaDecisionEngine
from app.desktop.overlay import ScreenOverlay
from app.graph import StepGraphExecutor
from app.memory import TaskCache
from app.skillops import SkillOpsEngine
from app.voice import LocalVoiceManager
from app.desktop.service import NexusDesktopService
from app.desktop.takeover import TakeoverGuard
from app.jobs.resume_builder import RoleResumeBuilder
from app.jobs.search_engine import JobSearchEngine
from app.llm.provider import LLMProvider
from app.mobile.relay_sync import CloudRelaySync
from app.models.db import create_db_engine
from app.rag.vector_store import LocalVectorStore
from app.sharing.composer import AchievementShareComposer


class AppContainer:
    """Dependency container wired around the single gitignored personal/ vault."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.vault = VaultManager(self.settings.resolve_vault_dir())
        self.secrets = SecretVault(
            self.vault.resolve_safe("secrets"),
            use_keyring=self.settings.nexus_use_keyring,
        )
        # Load user's saved Gemini/Groq keys from Windows Credential Manager (never printed/logged)
        if not self.settings.gemini_api_key:
            kr_gem = self.secrets.keyring.get_secret("gemini_api_key")
            if kr_gem:
                self.settings.gemini_api_key = kr_gem
        if not self.settings.groq_api_key:
            kr_groq = self.secrets.keyring.get_secret("groq_api_key")
            if kr_groq:
                self.settings.groq_api_key = kr_groq
        self.engine = create_db_engine(self.vault.db_path)
        self.vectors = LocalVectorStore(self.vault.vectors_dir)
        from app.memory.global_task_seeds import seed_global_playbooks

        seed_global_playbooks(self.vectors)
        self.llm = LLMProvider(self.settings)
        self.llm.ollama_idle_stop_sec = float(self.settings.nexus_ollama_idle_stop_sec)
        self.llm.llamacpp.idle_stop_sec = float(self.settings.llamacpp_idle_stop_sec)
        self.voice = LocalVoiceManager(self.vault.root)
        self.skills = SkillOpsEngine(self.vault.root)
        self.task_cache = TaskCache(self.vault.root)
        self.graph = StepGraphExecutor(self.vault, llm=self.llm)
        from app.decision.minilm_router import MiniLMIntentRouter

        minilm_router = None
        if getattr(self.settings, "nexus_enable_minilm_router", False):
            raw_m = (getattr(self.settings, "nexus_minilm_onnx_path", "") or "").strip()
            minilm_router = MiniLMIntentRouter(onnx_path=Path(raw_m) if raw_m else None)
        self.decision = DecisionHarness(
            system1=LayaDecisionEngine(enable_laya_hf=self.settings.nexus_enable_laya),
            system2_model=self.settings.ollama_model,
            context_token_budget=self.settings.nexus_decision_context_budget,
            minilm_router=minilm_router,
        )
        self.connectors = ConnectorRegistry(self.secrets)
        self.approvals = ApprovalService(
            self.vault,
            self.connectors,
            default_ttl_sec=self.settings.nexus_approval_ttl_sec,
        )
        self.browser = BrowserSessionManager(self.vault)
        self.overlay = ScreenOverlay()
        self.takeover = TakeoverGuard()
        self.desktop = NexusDesktopService(self.vault, self.settings)
        self.job_search = JobSearchEngine(self.settings)
        self.resume_builder = RoleResumeBuilder(self.vault, self.llm)
        self.share_composer = AchievementShareComposer(self.vault, self.llm)
        self.browser_engine = BrowserEngine(self.vault, cdp_port=self.settings.nexus_cdp_port)
        self.desktop_engine = DesktopUIEngine(self.vault)
        self.agent_loop = AgentLoop(self.llm, self.browser_engine, self.desktop_engine)
        self.orchestrator = CommandOrchestrator(self)
        self.relay = CloudRelaySync(self)

    def db_session(self) -> Generator[Session, None, None]:
        with Session(self.engine) as session:
            yield session


@lru_cache(maxsize=1)
def get_container() -> AppContainer:
    return AppContainer()


def get_session() -> Generator[Session, None, None]:
    yield from get_container().db_session()
