from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import REPO_ROOT, get_settings
from app.deps import AppContainer, get_container
from app.routers import (
    accounts_router,
    antigravity_router,
    approvals_router,
    desktop_router,
    jobs_router,
    live_router,
    mcp_router,
    meetings_router,
    memory_router,
    mobile_router,
    recruitment_router,
    settings_router,
    sharing_router,
    skills_router,
    vault_router,
    voice_graph_router,
    workflows_router,
)
from app.scheduler import NexusScheduler

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    import logging

    log = logging.getLogger("nexus.api")
    container = get_container()
    if container.settings.nexus_api_host in {"0.0.0.0", "::"} and not container.settings.nexus_remote_token.strip():
        log.warning(
            "NEXUS_API_HOST=%s without NEXUS_REMOTE_TOKEN! Set a strong NEXUS_REMOTE_TOKEN before exposing on LAN.",
            container.settings.nexus_api_host,
        )
    container.discovery.start()
    sched = NexusScheduler(container)
    sched.start()
    try:
        yield
    finally:
        sched.stop()
        container.discovery.stop()
        for closer in (
            getattr(container.lane_queue, "close", None),
            getattr(container.desktop, "close", None),
            getattr(container.relay, "close", None),
            getattr(container.llm, "close", None),
        ):
            if callable(closer):
                try:
                    closer()
                except Exception:
                    pass


app = FastAPI(
    title="NEXUS Personal AI Operating System API",
    version="0.2.0",
    description=(
        "Local-first personal AI operating system: multi-account hub, NEXUS Universal MCP, "
        "native PDF-spec desktop engine, career & resume tools, meetings, and Antigravity bridge."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def remote_token_auth_middleware(request: Request, call_next):
    """Enforce Bearer auth on non-loopback / proxied /api/* calls and fail closed on exposed binds."""
    from app.core.security import is_true_loopback_request

    live_settings = get_container().settings
    token = live_settings.nexus_remote_token.strip()
    api_host = live_settings.nexus_api_host.strip().lower()
    is_protected = (
        request.url.path.startswith("/api/")
        and request.url.path not in {"/api/health", "/api/mobile/pair/exchange"}
    )
    if is_protected:
        is_loopback = is_true_loopback_request(request)
        if token and not is_loopback:
            auth = request.headers.get("Authorization", "")
            expected = f"Bearer {token}"
            if not secrets.compare_digest(auth, expected):
                return JSONResponse(status_code=401, content={"detail": "Unauthorized: valid NEXUS_REMOTE_TOKEN required."})
        elif not token and api_host not in {"127.0.0.1", "::1", "localhost"} and not is_loopback:
            return JSONResponse(
                status_code=403,
                content={"detail": "Server bound to non-loopback host without NEXUS_REMOTE_TOKEN; refusing remote request."},
            )
    return await call_next(request)


app.include_router(vault_router.router)
app.include_router(accounts_router.router)
app.include_router(jobs_router.router)
app.include_router(sharing_router.router)
app.include_router(approvals_router.router)
app.include_router(recruitment_router.router)
app.include_router(desktop_router.router)
app.include_router(live_router.router)
app.include_router(mcp_router.router)
app.include_router(meetings_router.router)
app.include_router(mobile_router.router)
app.include_router(voice_graph_router.router)
app.include_router(skills_router.router)
app.include_router(memory_router.router)
app.include_router(antigravity_router.router)
app.include_router(settings_router.router)
app.include_router(workflows_router.router)


@app.get("/api/health")
def health(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return {
        "name": "NEXUS",
        "version": "0.3.0",
        "status": "ok",
        "vault_dir": str(container.vault.root),
        "vault_frozen": container.secrets.is_frozen(),
        "keyring": container.secrets.keyring.status(),
        "llm": container.llm.status(),
        "vectors": container.vectors.stats(),
        "desktop_policy_engine": container.desktop.permissions_status()["policy_engine"],
        "system1_engine": container.decision.system1.active_engine_name,
        "system2_model": container.settings.ollama_model,
    }


# Serve thin NEXUS Mobile command-only PWA under /mobile (zero heavy assets, zero models on phone)
_MOBILE_DIR = REPO_ROOT / "apps" / "mobile"
if _MOBILE_DIR.exists():
    @app.get("/mobile")
    @app.get("/mobile/")
    def serve_mobile_root():
        return FileResponse(str(_MOBILE_DIR / "index.html"))

    @app.get("/mobile/cyber_seed.json")
    def serve_mobile_cyber_seed():
        seed = REPO_ROOT / "apps" / "api" / "app" / "rag" / "data" / "cyber_seed.json"
        if seed.is_file():
            return FileResponse(str(seed), media_type="application/json")
        return JSONResponse(status_code=404, content={"detail": "Seed not found"})

    @app.get("/mobile/{asset_path:path}")
    def serve_mobile_asset(asset_path: str):
        candidate = (_MOBILE_DIR / asset_path).resolve()
        if _MOBILE_DIR.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(_MOBILE_DIR / "index.html"))


# Serve production-built web UI directly from FastAPI (single-process laptop app)
_WEB_DIST = REPO_ROOT / "apps" / "web" / "dist"
if _WEB_DIST.exists():
    _assets = _WEB_DIST / "assets"
    if _assets.exists():
        app.mount("/assets", StaticFiles(directory=str(_assets)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        candidate = (_WEB_DIST / full_path).resolve()
        if _WEB_DIST.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(_WEB_DIST / "index.html"))
