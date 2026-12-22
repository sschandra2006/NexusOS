from __future__ import annotations

from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException

from app.deps import AppContainer, get_container

router = APIRouter(prefix="/api/memory", tags=["task-cache"])


@router.get("/cache")
def list_task_cache(container: AppContainer = Depends(get_container)) -> List[Dict[str, Any]]:
    return container.task_cache.list_entries()


@router.delete("/cache")
def clear_task_cache(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.task_cache.clear()


@router.delete("/cache/{key}")
def delete_cache_entry(key: str, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    if not container.task_cache.delete(key):
        raise HTTPException(status_code=404, detail=f"Cache entry '{key}' not found.")
    return {"deleted": True, "key": key}
