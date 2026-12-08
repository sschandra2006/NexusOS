from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from app.deps import AppContainer, get_container, get_session
from app.jobs.matcher import score_job_against_profile
from app.models.db import JobApplication, JobListing, utc_now_iso
from app.models.schemas import (
    ApplicationStageUpdate,
    JobSearchRequest,
    JobUrlImportRequest,
    ResumeGenerateRequest,
)

router = APIRouter(prefix="/api", tags=["jobs-resumes"])


def _score_and_upsert_job(
    session: Session,
    container: AppContainer,
    raw_job: Dict[str, Any],
) -> JobListing:
    profile = container.vault.read_json("profile/profile.json", {})
    skills = container.vault.read_json("profile/skills.json", [])
    projects = container.vault.read_json("profile/projects.json", [])
    experience = container.vault.read_json("profile/experience.json", [])

    match = score_job_against_profile(raw_job, profile, skills, projects, experience)
    existing = session.exec(
        select(JobListing).where(JobListing.apply_url == raw_job["apply_url"])
    ).first()

    if existing:
        existing.title = raw_job.get("title", existing.title)
        existing.company = raw_job.get("company", existing.company)
        existing.location = raw_job.get("location", existing.location)
        existing.description = raw_job.get("description", existing.description)
        existing.required_skills_json = json.dumps(raw_job.get("required_skills", []))
        existing.match_score = match["overall_score"]
        existing.match_explanation_json = json.dumps(match)
        existing.last_checked_at = utc_now_iso()
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing

    row = JobListing(
        title=raw_job.get("title", "Role"),
        company=raw_job.get("company", "Company"),
        location=raw_job.get("location", "See posting"),
        work_mode=raw_job.get("work_mode", "unspecified"),
        employment_type=raw_job.get("employment_type", "full-time"),
        source_name=raw_job.get("source_name", "web_search"),
        apply_url=raw_job["apply_url"],
        description=raw_job.get("description", ""),
        required_skills_json=json.dumps(raw_job.get("required_skills", [])),
        match_score=match["overall_score"],
        match_explanation_json=json.dumps(match),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _serialize_job(row: JobListing) -> Dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "company": row.company,
        "location": row.location,
        "work_mode": row.work_mode,
        "employment_type": row.employment_type,
        "source_name": row.source_name,
        "apply_url": row.apply_url,
        "description": row.description,
        "required_skills": json.loads(row.required_skills_json or "[]"),
        "match_score": row.match_score,
        "match_explanation": json.loads(row.match_explanation_json or "{}"),
        "status": row.status,
        "last_checked_at": row.last_checked_at,
    }


@router.post("/jobs/search")
def search_jobs(
    payload: JobSearchRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    raw_jobs = container.job_search.search(
        query=payload.query,
        location=payload.location,
        remote_only=payload.remote_only,
        limit=payload.limit,
        boards=payload.boards,
    )
    saved: List[Dict[str, Any]] = []
    for raw in raw_jobs:
        row = _score_and_upsert_job(session, container, raw)
        saved.append(_serialize_job(row))
    saved.sort(key=lambda x: x["match_score"], reverse=True)

    searches = container.vault.read_json("jobs/searches.json", [])
    searches.append({"query": payload.query, "location": payload.location, "count": len(saved)})
    container.vault.write_json("jobs/searches.json", searches[-25:])
    return {"count": len(saved), "jobs": saved}


@router.post("/jobs/import-url")
def import_job_url(
    payload: JobUrlImportRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    try:
        raw = container.job_search.import_from_url(
            url=payload.url,
            role_title=payload.role_title,
            company=payload.company,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to fetch job URL: {exc}") from exc
    row = _score_and_upsert_job(session, container, raw)
    return _serialize_job(row)


@router.get("/jobs")
def list_jobs(
    status: str | None = None,
    session: Session = Depends(get_session),
) -> List[Dict[str, Any]]:
    stmt = select(JobListing).order_by(JobListing.match_score.desc(), JobListing.id.desc())
    if status:
        stmt = stmt.where(JobListing.status == status)
    rows = session.exec(stmt).all()
    return [_serialize_job(r) for r in rows]


@router.patch("/jobs/{job_id}/status")
def update_job_status(
    job_id: int,
    status: str,
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    row = session.get(JobListing, job_id)
    if not row:
        raise HTTPException(status_code=404, detail="Job not found.")
    row.status = status
    session.add(row)
    session.commit()
    session.refresh(row)
    return _serialize_job(row)


@router.post("/jobs/generate-resume")
def generate_role_resume(
    payload: ResumeGenerateRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    role_title = payload.role_title
    company = payload.company
    apply_url = payload.apply_url
    description = payload.job_description

    if payload.job_id:
        job = session.get(JobListing, payload.job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Referenced job_id not found.")
        role_title = role_title or job.title
        company = company or job.company
        apply_url = apply_url or job.apply_url
        description = description or job.description

    if not role_title or not company:
        raise HTTPException(status_code=400, detail="role_title and company are required.")

    built = container.resume_builder.build_for_role(
        role_title=role_title,
        company=company,
        job_description=description,
        include_cover_letter=payload.include_cover_letter,
    )

    app_row = JobApplication(
        job_id=payload.job_id,
        role_title=role_title,
        company=company,
        apply_url=apply_url,
        stage="resume_ready",
        resume_md_path=built["resume_md_path"],
        resume_pdf_path=built["resume_pdf_path"],
        resume_docx_path=built["resume_docx_path"],
        cover_letter_path=built["cover_letter_path"],
        tailored_summary=built["resume_md"][:500],
        missing_skills_json=json.dumps(built["missing_skills"]),
    )
    session.add(app_row)
    session.commit()
    session.refresh(app_row)
    container.vault.append_audit(
        "resume_generated",
        {"application_id": app_row.id, "role_title": role_title, "company": company},
    )
    return {
        "application": app_row,
        "resume_md": built["resume_md"],
        "cover_letter": built["cover_letter"],
        "matched_skills": built["matched_skills"],
        "missing_skills": built["missing_skills"],
        "llm_provider": built["llm_provider"],
    }


@router.get("/applications")
def list_applications(session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    rows = session.exec(select(JobApplication).order_by(JobApplication.id.desc())).all()
    out: List[Dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "id": r.id,
                "job_id": r.job_id,
                "role_title": r.role_title,
                "company": r.company,
                "apply_url": r.apply_url,
                "stage": r.stage,
                "missing_skills": json.loads(r.missing_skills_json or "[]"),
                "notes": r.notes,
                "has_pdf": bool(r.resume_pdf_path and Path(r.resume_pdf_path).exists()),
                "has_docx": bool(r.resume_docx_path and Path(r.resume_docx_path).exists()),
                "has_cover_letter": bool(r.cover_letter_path and Path(r.cover_letter_path).exists()),
                "updated_at": r.updated_at,
            }
        )
    return out


@router.patch("/applications/{app_id}")
def update_application_stage(
    app_id: int,
    payload: ApplicationStageUpdate,
    session: Session = Depends(get_session),
) -> JobApplication:
    row = session.get(JobApplication, app_id)
    if not row:
        raise HTTPException(status_code=404, detail="Application not found.")
    row.stage = payload.stage
    if payload.notes is not None:
        row.notes = payload.notes
    row.updated_at = utc_now_iso()
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


@router.get("/applications/{app_id}/download/{fmt}")
def download_application_file(
    app_id: int,
    fmt: str,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
):
    row = session.get(JobApplication, app_id)
    if not row:
        raise HTTPException(status_code=404, detail="Application not found.")
    mapping = {
        "pdf": row.resume_pdf_path,
        "docx": row.resume_docx_path,
        "md": row.resume_md_path,
        "cover_letter": row.cover_letter_path,
    }
    raw_path = mapping.get(fmt.lower())
    if not raw_path:
        raise HTTPException(status_code=400, detail="Unsupported format. Use pdf, docx, md, or cover_letter.")
    target = Path(raw_path).resolve()
    if container.vault.root not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="File not found in vault.")
    return FileResponse(path=str(target), filename=target.name)
