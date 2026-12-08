from __future__ import annotations

from typing import Any, Dict
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.deps import AppContainer, get_container
from app.routers import (
    accounts_router,
    approvals_router,
    jobs_router,
    recruitment_router,
    sharing_router,
    vault_router,
)

settings = get_settings()

app = FastAPI(
    title="NexusOS Personal AI Manager API",
    version="0.1.0",
    description="Local-first personal AI operating system for accounts, job search, tailored resumes, and professional sharing.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(vault_router.router)
app.include_router(accounts_router.router)
app.include_router(jobs_router.router)
app.include_router(sharing_router.router)
app.include_router(approvals_router.router)
app.include_router(recruitment_router.router)


@app.get("/api/health")
def health(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return {
        "status": "ok",
        "vault_dir": str(container.vault.root),
        "llm": container.llm.status(),
        "vectors": container.vectors.stats(),
    }
