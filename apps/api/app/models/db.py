from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from sqlmodel import Field, Session, SQLModel, create_engine


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class KnowledgeDocument(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    doc_type: str  # resume, certificate, note, github_readme
    file_path: str
    content_preview: str = ""
    chunk_count: int = 0
    indexed_at: str = Field(default_factory=utc_now_iso)


class ConnectedAccount(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    platform: str = Field(index=True, unique=True)  # github, linkedin, gmail, calendar, x
    account_label: str = ""
    status: str = "disconnected"  # connected, disconnected, error, manual_only
    scopes_json: str = "[]"
    capabilities_json: str = "{}"
    last_sync_at: Optional[str] = None
    last_error: Optional[str] = None


class JobListing(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    company: str
    location: str = "Remote"
    work_mode: str = "remote"
    employment_type: str = "full-time"
    source_name: str  # greenhouse, lever, ashby, web_search, manual_url
    apply_url: str = Field(index=True)
    description: str = ""
    required_skills_json: str = "[]"
    preferred_skills_json: str = "[]"
    match_score: float = 0.0
    match_explanation_json: str = "{}"
    status: str = "open"  # open, saved, dismissed, applied
    last_checked_at: str = Field(default_factory=utc_now_iso)
    created_at: str = Field(default_factory=utc_now_iso)


class JobApplication(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: Optional[int] = Field(default=None, index=True)
    role_title: str
    company: str
    apply_url: str
    stage: str = "resume_ready"  # saved, resume_ready, applied, interviewing, offer, rejected
    resume_md_path: str = ""
    resume_pdf_path: str = ""
    resume_docx_path: str = ""
    cover_letter_path: str = ""
    tailored_summary: str = ""
    missing_skills_json: str = "[]"
    notes: str = ""
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class ShareBatch(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    source_type: str  # achievement, project, github_release, custom
    source_title: str
    raw_input: str
    status: str = "draft"  # draft, pending_approval, partially_shared, shared, cancelled
    created_at: str = Field(default_factory=utc_now_iso)


class ShareItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    batch_id: int = Field(index=True)
    platform: str  # linkedin, github, x
    title: str = ""
    content: str
    status: str = "draft"  # draft, pending_approval, approved, published, manual_ready, failed
    published_url: str = ""
    error: str = ""
    updated_at: str = Field(default_factory=utc_now_iso)


class ApprovalItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    action_type: str  # publish_share, update_github_readme, send_email, create_calendar_event
    target_platform: str
    target_account: str = ""
    summary: str
    payload_json: str
    payload_hash: str
    source_refs_json: str = "[]"
    status: str = "pending"  # pending, approved, executed, rejected, cancelled
    result_json: str = "{}"
    created_at: str = Field(default_factory=utc_now_iso)
    decided_at: Optional[str] = None


class RecruitmentItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    source: str = "gmail"
    sender: str = ""
    subject: str
    company: str = ""
    role_title: str = ""
    stage: str = "update"  # recruiter_outreach, interview_invite, assessment, rejection, offer, update
    interview_at: Optional[str] = None
    meeting_link: str = ""
    summary: str = ""
    draft_reply: str = ""
    linked_application_id: Optional[int] = None
    created_at: str = Field(default_factory=utc_now_iso)


def create_db_engine(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    return engine


def get_session(engine) -> Session:
    return Session(engine)
