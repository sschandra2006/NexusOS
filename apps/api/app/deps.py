from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Generator
from sqlmodel import Session

from app.agent.browser_engine import BrowserEngine
from app.agent.desktop_engine import DesktopUIEngine
from app.agent.loop import AgentLoop
from app.approvals.service import ApprovalService
from app.browser.blood_client import BloodBrowserClient
from app.browser.session_manager import BrowserSessionManager
from app.connectors.registry import ConnectorRegistry
from app.core.config import Settings, get_settings
from app.core.lane_queue import LaneQueueManager
from app.core.orchestrator import CommandOrchestrator
from app.core.projects_registry import ProjectsRegistry
from app.core.security import SecretVault
from app.core.vault import VaultManager
from app.decision import DecisionHarness, LayaDecisionEngine
from app.desktop.delegate import delegate_task
from app.desktop.overlay import ScreenOverlay
from app.desktop.print_tool import print_pdf, validate_pdf_file
from app.evolution import EvolutionEngine
from app.graph import StepGraphExecutor
from app.memory import TaskCache
from app.skillops import SkillOpsEngine
from app.voice import LocalVoiceManager
from app.workflows import WorkflowRuntime
from app.desktop.service import NexusDesktopService
from app.desktop.takeover import TakeoverGuard
from app.jobs.resume_builder import RoleResumeBuilder
from app.jobs.search_engine import JobSearchEngine
from app.llm.provider import LLMProvider
from app.mobile.discovery import (
    NexusMdnsAdvertiser,
    PairingCodeManager,
    compute_device_fingerprint,
)
from app.mobile.file_finder import EphemeralFileTransferStore
from app.mobile.relay_sync import CloudRelaySync
from app.models.db import create_db_engine
from app.rag.cyber_corpus import CyberCorpusStore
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
        # Load user's saved Gemini/Groq/Relay keys from Windows Credential Manager (never printed/logged)
        if not self.settings.gemini_api_key:
            kr_gem = self.secrets.keyring.get_secret("gemini_api_key")
            if kr_gem:
                self.settings.gemini_api_key = kr_gem
        if not self.settings.groq_api_key:
            kr_groq = self.secrets.keyring.get_secret("groq_api_key")
            if kr_groq:
                self.settings.groq_api_key = kr_groq
        if not self.settings.nexus_relay_token:
            kr_relay = self.secrets.keyring.get_secret("nexus_relay_token")
            if kr_relay:
                self.settings.nexus_relay_token = kr_relay
        # Load persisted non-secret runtime settings from vault config.json
        vault_cfg = self.vault.read_json("config.json", {})
        if isinstance(vault_cfg, dict):
            if not self.settings.nexus_relay_url and vault_cfg.get("nexus_relay_url"):
                self.settings.nexus_relay_url = str(vault_cfg["nexus_relay_url"]).strip().rstrip("/")
            if vault_cfg.get("nexus_relay_poll_sec"):
                try:
                    self.settings.nexus_relay_poll_sec = max(10, min(300, int(vault_cfg["nexus_relay_poll_sec"])))
                except (TypeError, ValueError):
                    pass
            if "meshpool_enabled" in vault_cfg:
                self.settings.meshpool_enabled = bool(vault_cfg["meshpool_enabled"])
            if vault_cfg.get("meshpool_base_url"):
                self.settings.meshpool_base_url = str(vault_cfg["meshpool_base_url"]).strip().rstrip("/")
            if vault_cfg.get("meshpool_model") is not None:
                self.settings.meshpool_model = str(vault_cfg["meshpool_model"]).strip()
        self.engine = create_db_engine(self.vault.db_path)
        self.vectors = LocalVectorStore(self.vault.vectors_dir)
        self.cyber_corpus = CyberCorpusStore(self.vault.db_path.parent / "cyber_corpus.db")
        from app.memory.global_task_seeds import seed_global_playbooks

        seed_global_playbooks(self.vectors)
        self.llm = LLMProvider(self.settings)
        self.llm.ollama_idle_stop_sec = float(self.settings.nexus_ollama_idle_stop_sec)
        self.llm.llamacpp.idle_stop_sec = float(self.settings.llamacpp_idle_stop_sec)
        self.voice = LocalVoiceManager(self.vault.root)
        self.skills = SkillOpsEngine(self.vault.root)
        self.task_cache = TaskCache(self.vault.root)
        self.evolution = EvolutionEngine(self.vault.root)
        self.graph = StepGraphExecutor(
            self.vault,
            llm=self.llm,
            cdp_port=self.settings.nexus_cdp_port,
            chrome_profile=self.settings.nexus_chrome_profile,
        )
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
        self.browser_engine = BrowserEngine(
            self.vault,
            cdp_port=self.settings.nexus_cdp_port,
            chrome_profile=self.settings.nexus_chrome_profile,
            chrome_profile_dir=self.settings.nexus_chrome_profile_dir,
        )
        self.desktop_engine = DesktopUIEngine(self.vault)
        self.lane_queue = LaneQueueManager()
        self.projects_registry = ProjectsRegistry(self.vault.root)
        self.blood_browser = BloodBrowserClient(
            timeout_sec=self.settings.obscura_timeout_sec,
            obscura_bin=self.settings.obscura_bin,
        )

        def _wf_step_exec(tool: str, args: dict, ctx: dict) -> dict:
            if tool == "browser_open":
                return self.browser_engine.open_url(str(args.get("url") or ""), new_tab=bool(args.get("new_tab", False)))
            if tool == "browser_download_attachment":
                ev = ctx.get("event") or {}
                return self.browser_engine.download_attachment(
                    click_selector=str(args.get("click_selector") or ev.get("selector") or ""),
                    dest_dir=str(args.get("dest_dir") or ctx.get("quarantine_dir") or ""),
                    allowed_extensions=args.get("extensions") or [".pdf"],
                )
            if tool == "verify_file":
                p_str = str(args.get("file_path") or ctx.get("last_file_path") or "")
                ok, pages, msg = validate_pdf_file(
                    Path(p_str),
                    max_mb=float(args.get("max_mb", 25.0)),
                    max_pages=int(args.get("max_pages", 15)),
                )
                return {"ok": ok, "pages": pages, "message": msg, "error": "" if ok else msg, "file_path": p_str}
            if tool in {"print_pdf", "print_file"}:
                p_str = str(args.get("file_path") or ctx.get("last_file_path") or "")
                return print_pdf(
                    p_str,
                    method=str(args.get("method") or "ctrl_p"),
                    copies=int(args.get("copies", 1)),
                    max_pages=int(args.get("max_pages", 15)),
                    user_confirmed_printer=bool(args.get("user_confirmed_printer") or ctx.get("printer_confirmed")),
                    dry_run=bool(ctx.get("dry_run", False)),
                )
            if tool == "delegate":
                return delegate_task(
                    self.projects_registry,
                    str(args.get("target") or ""),
                    str(args.get("task") or ""),
                    dry_run=bool(ctx.get("dry_run", False)),
                    browser_engine=self.browser_engine,
                )
            if tool == "blood_fetch":
                return self.blood_browser.fetch_public(str(args.get("url") or ""))
            return {"ok": False, "error": f"Unknown workflow step tool '{tool}'."}

        self.workflows = WorkflowRuntime(self.vault.root, step_executor=_wf_step_exec)
        self.agent_loop = AgentLoop(self.llm, self.browser_engine, self.desktop_engine)
        self.orchestrator = CommandOrchestrator(self)
        self.file_transfers = EphemeralFileTransferStore()
        self.relay = CloudRelaySync(self)
        self.pairing_codes = PairingCodeManager()
        self.device_fingerprint = compute_device_fingerprint(str(self.vault.root), self.settings.nexus_api_port)
        self.discovery = NexusMdnsAdvertiser(
            port=self.settings.nexus_api_port,
            fingerprint=self.device_fingerprint,
            has_relay=self.relay.is_configured(),
            enabled=self.settings.nexus_mdns_enabled,
        )

    def db_session(self) -> Generator[Session, None, None]:
        with Session(self.engine) as session:
            yield session


@lru_cache(maxsize=1)
def get_container() -> AppContainer:
    return AppContainer()


def get_session() -> Generator[Session, None, None]:
    yield from get_container().db_session()
