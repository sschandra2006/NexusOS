from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlmodel import Session, select

from app.core.security import sanitize_untrusted_text
from app.deps import AppContainer, get_container, get_session
from app.models.db import KnowledgeDocument
from app.models.schemas import (
    AchievementItemIn,
    AssistantChatRequest,
    ProfileFactIn,
    ProfileUpdate,
    ProjectItemIn,
    SkillItemIn,
)
from app.rag.vector_store import extract_text_from_file

router = APIRouter(prefix="/api", tags=["vault-profile"])

ALLOWED_SECTIONS = {
    "facts": "profile/facts.json",
    "skills": "profile/skills.json",
    "experience": "profile/experience.json",
    "education": "profile/education.json",
    "projects": "profile/projects.json",
    "achievements": "profile/achievements.json",
}


ALLOWED_UPLOAD_EXTENSIONS = frozenset({".pdf", ".docx", ".txt", ".md", ".csv", ".json"})
MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB
_LAST_PROFILE_DIGEST: Dict[str, str] = {}


def _reindex_profile_into_vectors(container: AppContainer) -> None:
    import hashlib

    profile = container.vault.read_json("profile/profile.json", {})
    sections = {
        sec: container.vault.read_json(path, [])
        for sec, path in ALLOWED_SECTIONS.items()
    }
    text = json.dumps({"profile": profile, **sections}, indent=2, ensure_ascii=False)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    key = str(container.vault.root)
    if _LAST_PROFILE_DIGEST.get(key) == digest:
        return
    container.vectors.upsert_document(
        source_id="profile:canonical",
        title="Verified Personal Profile",
        doc_type="profile",
        text=text,
    )
    _LAST_PROFILE_DIGEST[key] = digest


@router.get("/profile")
def get_profile(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    profile = container.vault.read_json("profile/profile.json", {})
    sections = {
        sec: container.vault.read_json(path, [])
        for sec, path in ALLOWED_SECTIONS.items()
    }
    filled_fields = sum(1 for k in ["full_name", "headline", "email", "summary"] if profile.get(k))
    total_items = sum(len(v) for v in sections.values())
    completeness = min(100, int((filled_fields / 4) * 50 + min(total_items, 10) * 5))
    return {"profile": profile, "sections": sections, "completeness": completeness}


@router.put("/profile")
def update_profile(
    payload: ProfileUpdate,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    data = payload.model_dump()
    container.vault.write_json("profile/profile.json", data)
    _reindex_profile_into_vectors(container)
    container.vault.append_audit("profile_updated", {"fields": list(data.keys())})
    return {"profile": data}


@router.get("/profile/sections/{section}")
def list_section(section: str, container: AppContainer = Depends(get_container)) -> List[Any]:
    if section not in ALLOWED_SECTIONS:
        raise HTTPException(status_code=404, detail="Unknown profile section.")
    return container.vault.read_json(ALLOWED_SECTIONS[section], [])


@router.post("/profile/sections/{section}")
def add_section_item(
    section: str,
    item: Dict[str, Any],
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if section not in ALLOWED_SECTIONS:
        raise HTTPException(status_code=404, detail="Unknown profile section.")
    if section == "facts":
        validated = ProfileFactIn(**item).model_dump()
    elif section == "skills":
        validated = SkillItemIn(**item).model_dump()
    elif section == "projects":
        validated = ProjectItemIn(**item).model_dump()
    elif section == "achievements":
        validated = AchievementItemIn(**item).model_dump()
    else:
        validated = item

    rel_path = ALLOWED_SECTIONS[section]
    items = container.vault.read_json(rel_path, [])
    items.append(validated)
    container.vault.write_json(rel_path, items)
    _reindex_profile_into_vectors(container)
    container.vault.append_audit("profile_section_added", {"section": section})
    return {"items": items}


@router.delete("/profile/sections/{section}/{index}")
def delete_section_item(
    section: str,
    index: int,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if section not in ALLOWED_SECTIONS:
        raise HTTPException(status_code=404, detail="Unknown profile section.")
    rel_path = ALLOWED_SECTIONS[section]
    items = container.vault.read_json(rel_path, [])
    if index < 0 or index >= len(items):
        raise HTTPException(status_code=404, detail="Item index out of range.")
    items.pop(index)
    container.vault.write_json(rel_path, items)
    _reindex_profile_into_vectors(container)
    return {"items": items}


@router.get("/documents")
def list_documents(session: Session = Depends(get_session)) -> List[KnowledgeDocument]:
    return list(session.exec(select(KnowledgeDocument).order_by(KnowledgeDocument.id.desc())).all())


@router.post("/documents/upload")
def upload_document(
    file: UploadFile = File(...),
    doc_type: str = Form("resume"),
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> KnowledgeDocument:
    safe_name = Path(file.filename or "document.txt").name
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext or 'none'}'. Allowed: {', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))}",
        )
    raw_bytes = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds 15 MB limit.")
    folder_map = {
        "resume": "documents/resumes",
        "certificate": "documents/certificates",
        "note": "documents/notes",
    }
    sub = folder_map.get(doc_type, "documents/notes")
    dest = container.vault.resolve_safe(f"{sub}/{safe_name}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw_bytes)

    extracted = sanitize_untrusted_text(extract_text_from_file(dest))
    source_id = f"doc:{sub}/{safe_name}"
    chunks = container.vectors.upsert_document(
        source_id=source_id,
        title=safe_name,
        doc_type=doc_type,
        text=extracted,
        metadata={"file_path": str(dest)},
    )
    record = KnowledgeDocument(
        title=safe_name,
        doc_type=doc_type,
        file_path=str(dest),
        content_preview=extracted[:400],
        chunk_count=chunks,
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    container.vault.append_audit("document_uploaded", {"title": safe_name, "doc_type": doc_type, "chunks": chunks})
    return record


@router.delete("/documents/{doc_id}")
def delete_document(
    doc_id: int,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    doc = session.get(KnowledgeDocument, doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    file_path = Path(doc.file_path)
    if file_path.exists() and container.vault.root in file_path.resolve().parents:
        file_path.unlink()
    container.vectors.delete_source(f"doc:{doc.doc_type}/{doc.title}")
    # Also try canonical path cleanup
    for prefix in ["documents/resumes", "documents/certificates", "documents/notes"]:
        container.vectors.delete_source(f"doc:{prefix}/{doc.title}")
    session.delete(doc)
    session.commit()
    return {"deleted": True, "id": doc_id}


@router.post("/assistant/chat")
def assistant_chat(
    payload: AssistantChatRequest,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    _reindex_profile_into_vectors(container)
    hits = container.vectors.search(payload.message, top_k=5) if payload.include_documents else []
    profile = container.vault.read_json("profile/profile.json", {})
    skills = container.vault.read_json("profile/skills.json", [])
    projects = container.vault.read_json("profile/projects.json", [])
    achievements = container.vault.read_json("profile/achievements.json", [])

    sources = [
        {"title": h["title"], "doc_type": h["doc_type"], "score": h["score"], "snippet": h["text"][:220]}
        for h in hits
    ]
    context_blob = json.dumps(
        {
            "profile": profile,
            "skills": skills,
            "projects": projects,
            "achievements": achievements,
            "retrieved_snippets": sources,
        },
        indent=2,
        ensure_ascii=False,
    )

    fallback = (
        f"Based on your personal vault ({container.vault.root}):\n"
        f"- Name: {profile.get('full_name') or 'Not set yet'}\n"
        f"- Target roles: {', '.join(profile.get('target_roles', [])) or 'Not set'}\n"
        f"- Verified skills: {', '.join(s.get('name', '') for s in skills) or 'None added yet'}\n"
        f"- Projects: {', '.join(p.get('name', '') for p in projects) or 'None added yet'}\n\n"
        + (
            "Relevant retrieved vault excerpts:\n" + "\n".join(f"• [{s['title']}] {s['snippet']}" for s in sources)
            if sources
            else "Tip: Add your profile details or upload your master resume in My Vault so I can answer with full context."
        )
    )

    system_prompt = (
        "You are NEXUS, the user's personal career and account manager AI. "
        "Answer using ONLY verified facts from the user's personal vault context provided below. "
        "If information is missing, explicitly state what is missing instead of guessing or fabricating. "
        "Cite the source title when referencing documents or projects."
    )
    res = container.llm.generate(
        prompt=f"User Request: {payload.message}\n\nPersonal Vault Context:\n{context_blob[:8000]}",
        system_prompt=system_prompt,
        fallback_text=fallback,
    )
    return {"reply": res["text"], "provider": res["provider"], "sources": sources}
