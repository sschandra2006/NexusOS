from __future__ import annotations

import logging
import threading
from typing import Optional
from apscheduler.schedulers.background import BackgroundScheduler
from sqlmodel import Session

from app.voice.stt import unload_whisper

logger = logging.getLogger(__name__)


class NexusScheduler:
    """Background scheduler: retention cleanup, zero-VRAM idle model unloading, and Cloud Relay Start Check."""

    def __init__(self, container) -> None:
        self.container = container
        self.scheduler: Optional[BackgroundScheduler] = None

    def start(self) -> None:
        if not self.container.settings.nexus_scheduler_enabled:
            return
        if self.scheduler is not None:
            return
        sched = BackgroundScheduler(daemon=True)
        sched.add_job(self._run_retention_cleanup, "interval", hours=12, id="artifact_retention_cleanup")
        sched.add_job(self._run_idle_hardware_reaper, "interval", seconds=60, id="idle_hardware_reaper")
        sched.add_job(self._run_workflow_watchers, "interval", seconds=10, id="workflow_watchers_tick")
        poll_sec = max(10, int(getattr(self.container.settings, "nexus_relay_poll_sec", 20)))
        sched.add_job(self._run_relay_poll, "interval", seconds=poll_sec, id="cloud_relay_poll")
        sched.start()
        self.scheduler = sched

        # Run initial Desktop "Start Check" immediately in a daemon thread (non-blocking)
        if getattr(self.container, "relay", None) and self.container.relay.is_configured():
            threading.Thread(
                target=self.container.relay.run_sync,
                kwargs={"is_start_check": True},
                daemon=True,
                name="nexus-start-check",
            ).start()

    def stop(self) -> None:
        if self.scheduler is not None:
            self.scheduler.shutdown(wait=False)
            self.scheduler = None

    def _run_idle_hardware_reaper(self) -> None:
        """Auto-unload CPU Whisper & lazy Ollama server after idle timeout (0 MB idle VRAM)."""
        try:
            whisper_idle = float(getattr(self.container.settings, "nexus_whisper_idle_unload_sec", 300))
            if unload_whisper(only_if_idle_sec=whisper_idle):
                logger.info("Unloaded idle faster-whisper CPU model.")
            from app.voice.stt_onnx import unload_onnx_stt

            if unload_onnx_stt(only_if_idle_sec=whisper_idle):
                logger.info("Unloaded idle ONNX STT CPU model.")
        except Exception as exc:
            logger.warning("Whisper/ONNX STT idle unload failed: %s", exc)
        try:
            ollama_idle = float(getattr(self.container.settings, "nexus_ollama_idle_stop_sec", 600))
            if self.container.llm.stop_managed_ollama(only_if_idle_sec=ollama_idle):
                logger.info("Stopped idle lazy-managed ollama serve process.")
        except Exception as exc:
            logger.warning("Ollama idle stop failed: %s", exc)
        try:
            llama_idle = float(getattr(self.container.settings, "llamacpp_idle_stop_sec", 600))
            if hasattr(self.container.llm, "stop_managed_llamacpp") and self.container.llm.stop_managed_llamacpp(
                only_if_idle_sec=llama_idle
            ):
                logger.info("Stopped idle lazy-managed llama-server process.")
        except Exception as exc:
            logger.warning("llama-server idle stop failed: %s", exc)

    def _run_workflow_watchers(self) -> None:
        try:
            wf = getattr(self.container, "workflows", None)
            if wf is not None:
                wf.tick_folder_watchers()
        except Exception as exc:
            logger.warning("Workflow watcher tick failed: %s", exc)

    def _run_relay_poll(self) -> None:
        try:
            if getattr(self.container, "relay", None) and self.container.relay.is_configured():
                self.container.relay.run_sync(is_start_check=False)
        except Exception as exc:
            logger.warning("Cloud relay poll failed: %s", exc)

    def _run_retention_cleanup(self) -> None:
        try:
            with Session(self.container.engine) as session:
                deleted = self.container.desktop.cleanup_old_artifacts(session)
                if deleted:
                    self.container.vault.append_audit("artifact_retention_cleanup", {"deleted_runs": deleted})
        except Exception as exc:
            logger.warning("Artifact cleanup failed: %s", exc)
