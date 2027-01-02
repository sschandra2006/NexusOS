from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from sqlalchemy import event, text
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
    account_id: str = Field(default="", index=True)  # e.g., "github:default", "google:personal", "browser:college"
    platform: str = Field(index=True)  # github, linkedin, gmail, calendar, drive, cloudflare, instagram, x, browser
    account_label: str = ""
    auth_tier: str = "scoped_token"  # oauth | scoped_token | mcp | browser_session | manual_only
    autonomy_level: int = 3  # 1=read, 2=draft, 3=approve_writes, 4=narrow_auto
    risk_policy_json: str = "{}"
    status: str = "disconnected"  # connected, disconnected, error, manual_only, frozen
    scopes_json: str = "[]"
    capabilities_json: str = "{}"
    token_expires_at: Optional[str] = None
    browser_profile_dir: str = ""
    site_url: str = ""
    is_frozen: bool = False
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
    platform: str  # linkedin, github, x, instagram
    title: str = ""
    content: str
    status: str = "draft"  # draft, pending_approval, approved, published, manual_ready, failed
    published_url: str = ""
    error: str = ""
    updated_at: str = Field(default_factory=utc_now_iso)


class ApprovalItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    action_type: str  # publish_share, update_github_readme, send_email, create_calendar_event, cloudflare_dns_update, desktop_act, ...
    target_platform: str
    target_account: str = ""
    account_id: str = ""
    risk_tier: str = "high"  # low | medium | high | critical
    summary: str
    payload_json: str
    payload_hash: str
    source_refs_json: str = "[]"
    window_hwnd: str = ""
    frame_sha256: str = ""
    dpi_scale: float = 1.0
    crop_rect_json: str = "{}"
    expires_at: Optional[str] = None
    status: str = "pending"  # pending, approved, executed, rejected, cancelled, expired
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


class DesktopRun(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    task: str
    target_window: str = ""
    target_hwnd: str = ""
    mode: str = "preview"  # preview | practice | live
    model_id: str = ""
    status: str = "idle"  # idle | observing | awaiting_approval | paused | completed | stopped | failed
    step_count: int = 0
    unchanged_count: int = 0
    stop_reason: str = ""
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: Optional[str] = None


class DesktopStep(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: int = Field(index=True)
    step_index: int
    action_type: str  # click | type_text | scroll | wait | done | ask_user
    target_label: str = ""
    sanitized_action_json: str = "{}"
    expected_change: str = ""
    reason: str = ""
    approval_decision: str = "pending"  # pending | approved | rejected | cancelled | blocked
    verification_result: str = "pending"  # pending | passed | failed | uncertain
    verification_evidence: str = ""
    before_image_rel: str = ""
    after_image_rel: str = ""
    frame_sha256: str = ""
    created_at: str = Field(default_factory=utc_now_iso)


class MeetingSession(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    meeting_url: str = ""
    scheduled_at: str = ""
    attendees_json: str = "[]"
    context_notes: str = ""
    prep_brief: str = ""
    transcript_sanitized: str = ""
    summary: str = ""
    action_items_json: str = "[]"
    followup_email_draft: str = ""
    status: str = "prepared"  # prepared | summarized | completed
    created_at: str = Field(default_factory=utc_now_iso)


class LinkedInProfileDraft(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    target_role: str = ""
    headline: str = ""
    about_bio: str = ""
    experience_bullets_json: str = "[]"
    skills_list_json: str = "[]"
    source_refs_json: str = "[]"
    status: str = "draft"
    created_at: str = Field(default_factory=utc_now_iso)


class RemoteCommand(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    source: str = "antigravity_web"  # antigravity_web | phone_pwa | mcp | nexus_mobile | mobile_queue
    cloud_id: Optional[str] = Field(default=None, index=True)  # Idempotency UUID from Cloud Relay
    device_id: str = ""
    command_text: str
    target_project: str = ""
    execution_policy: str = "auto_safe"  # auto_safe | confirm_on_desktop
    status: str = "queued"  # queued | running | completed | blocked | failed | cancelled | expired | needs_desktop
    result_summary: str = ""
    attachment_meta_json: str = ""
    expires_at: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)
    finished_at: Optional[str] = None


class ChatMessage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(default="default", index=True)
    source: str = Field(default="desktop_ui", index=True)  # desktop_mic | desktop_ui | mobile_lan | mobile_queue
    role: str = Field(default="user")  # user | assistant | system
    content: str
    provider: str = ""
    status: str = "completed"  # completed | blocked | failed | needs_desktop
    decision_route: str = ""
    latency_ms: float = 0.0
    remote_command_id: Optional[int] = Field(default=None, index=True)
    created_at: str = Field(default_factory=utc_now_iso, index=True)


def _migrate_sqlite_columns(engine) -> None:
    """Safely add new columns to existing SQLite tables created by earlier NexusOS versions."""
    migrations: Dict[str, List[tuple[str, str]]] = {
        "connectedaccount": [
            ("account_id", "TEXT DEFAULT ''"),
            ("auth_tier", "TEXT DEFAULT 'scoped_token'"),
            ("autonomy_level", "INTEGER DEFAULT 3"),
            ("risk_policy_json", "TEXT DEFAULT '{}'"),
            ("token_expires_at", "TEXT"),
            ("browser_profile_dir", "TEXT DEFAULT ''"),
            ("site_url", "TEXT DEFAULT ''"),
            ("is_frozen", "INTEGER DEFAULT 0"),
        ],
        "approvalitem": [
            ("account_id", "TEXT DEFAULT ''"),
            ("risk_tier", "TEXT DEFAULT 'high'"),
            ("window_hwnd", "TEXT DEFAULT ''"),
            ("frame_sha256", "TEXT DEFAULT ''"),
            ("dpi_scale", "REAL DEFAULT 1.0"),
            ("crop_rect_json", "TEXT DEFAULT '{}'"),
            ("expires_at", "TEXT"),
        ],
        "remotecommand": [
            ("cloud_id", "TEXT"),
            ("device_id", "TEXT DEFAULT ''"),
            ("execution_policy", "TEXT DEFAULT 'auto_safe'"),
            ("attachment_meta_json", "TEXT DEFAULT ''"),
            ("expires_at", "TEXT"),
        ],
    }
    with engine.begin() as conn:
        for table, cols in migrations.items():
            existing_rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
            if not existing_rows:
                continue
            existing_names = {row[1] for row in existing_rows}
            for col_name, col_def in cols:
                if col_name not in existing_names:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"))


def create_db_engine(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _conn_record):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA busy_timeout=5000;")
            cur.execute("PRAGMA synchronous=NORMAL;")
        finally:
            cur.close()

    SQLModel.metadata.create_all(engine)
    _migrate_sqlite_columns(engine)
    return engine


def get_session(engine) -> Session:
    return Session(engine)
