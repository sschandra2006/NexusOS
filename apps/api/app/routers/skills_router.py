from __future__ import annotations

from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.deps import AppContainer, get_container

router = APIRouter(prefix="/api/skills", tags=["skillops"])


class SkillRetrieveRequest(BaseModel):
    query: str
    top_k: int = 3


@router.get("")
def list_skills(container: AppContainer = Depends(get_container)) -> List[Dict[str, Any]]:
    return container.skills.list_skills()


@router.get("/top")
def top_skills(limit: int = 3, container: AppContainer = Depends(get_container)) -> List[Dict[str, Any]]:
    return container.skills.top_skills(limit=max(1, min(10, limit)))


@router.post("/retrieve")
def retrieve_skills(payload: SkillRetrieveRequest, container: AppContainer = Depends(get_container)) -> List[Dict[str, Any]]:
    return container.skills.retrieve(payload.query, top_k=max(1, min(8, payload.top_k)))


@router.post("/maintain")
def maintain_skills(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    return container.skills.maintain()


@router.delete("/{skill_id}")
def delete_skill(skill_id: str, container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    if not container.skills.delete_skill(skill_id):
        raise HTTPException(status_code=404, detail=f"Skill '{skill_id}' not found.")
    return {"deleted": True, "skill_id": skill_id}
