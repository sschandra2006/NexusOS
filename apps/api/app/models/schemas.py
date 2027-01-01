from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class ProfileUpdate(BaseModel):
    full_name: str = ""
    headline: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    summary: str = ""
    target_roles: List[str] = Field(default_factory=list)
    preferred_locations: List[str] = Field(default_factory=list)
    work_preferences: List[str] = Field(default_factory=list)
    graduation_year: str = ""
    writing_tone: str = ""


class ProfileFactIn(BaseModel):
    category: str = "general"
    statement: str
    source: str = "user_entered"
    verified: bool = True


class SkillItemIn(BaseModel):
    name: str
    level: str = "intermediate"
    evidence: str = ""


class ProjectItemIn(BaseModel):
    name: str
    description: str
    tech_stack: List[str] = Field(default_factory=list)
    repo_url: str = ""
    highlights: List[str] = Field(default_factory=list)


class AchievementItemIn(BaseModel):
    title: str
    date: str = ""
    summary: str
    evidence_url: str = ""
    tags: List[str] = Field(default_factory=list)


class AssistantChatRequest(BaseModel):
    message: str
    include_documents: bool = True


class ConnectAccountRequest(BaseModel):
    account_id: str = ""
    account_label: str = ""
    access_token: str = ""
    refresh_token: str = ""
    auth_tier: str = ""
    autonomy_level: int = 3
    site_url: str = ""
    extra: Dict[str, Any] = Field(default_factory=dict)


class AccountAutonomyUpdate(BaseModel):
    autonomy_level: int = Field(ge=1, le=4)
    is_frozen: Optional[bool] = None


class BrowserAccountCreateRequest(BaseModel):
    account_label: str
    site_url: str
    autonomy_level: int = Field(default=3, ge=1, le=4)


class CloudflareDnsUpdateRequest(BaseModel):
    account_id: str = ""
    zone_id: str
    zone_name: str = ""
    record_id: str = ""
    record_type: str = "A"
    name: str
    content: str
    proxied: bool = False
    ttl: int = 1


class JobSearchRequest(BaseModel):
    query: str
    location: str = ""
    remote_only: bool = False
    limit: int = 15
    boards: List[str] = Field(default_factory=lambda: ["web", "greenhouse", "lever", "ashby"])


class JobUrlImportRequest(BaseModel):
    url: str
    role_title: str = ""
    company: str = ""


class ResumeGenerateRequest(BaseModel):
    job_id: Optional[int] = None
    role_title: str = ""
    company: str = ""
    apply_url: str = ""
    job_description: str = ""
    include_cover_letter: bool = True


class ApplicationStageUpdate(BaseModel):
    stage: str
    notes: Optional[str] = None


class ShareComposeRequest(BaseModel):
    source_type: str = "achievement"  # achievement, project, github_release, custom
    title: str
    details: str
    url: str = ""
    platforms: List[str] = Field(default_factory=lambda: ["linkedin", "github"])


class ShareQueueRequest(BaseModel):
    source_type: str = "achievement"
    source_title: str
    raw_input: str
    items: List[Dict[str, str]]  # [{platform, title, content}]


class GitHubReadmePolishRequest(BaseModel):
    repo_full_name: str
    goal: str = "Make the README clear, professional, and recruiter-friendly using verified repo details."


class ApprovalDecisionRequest(BaseModel):
    decision: str  # approve, reject, cancel
    edited_payload: Optional[Dict[str, Any]] = None
    channel: str = "local"  # local | remote


class RecruitmentAnalyzeRequest(BaseModel):
    sender: str = ""
    subject: str
    body: str
    linked_application_id: Optional[int] = None


class LinkedInProfileDraftRequest(BaseModel):
    target_role: str = ""
    focus_notes: str = ""


class MeetingBriefRequest(BaseModel):
    title: str
    meeting_url: str = ""
    scheduled_at: str = ""
    attendees: List[str] = Field(default_factory=list)
    context_notes: str = ""


class MeetingSummarizeRequest(BaseModel):
    transcript: str


class AntigravityDispatchRequest(BaseModel):
    command_text: str
    target_project: str = ""
    mode: str = "plan"  # plan | accept-edits
    execute: bool = False


class McpServerEntryRequest(BaseModel):
    id: str
    name: str
    command: str = ""
    args: List[str] = Field(default_factory=list)
    enabled: bool = False
    risk_tier: str = "high"
    description: str = ""
    transport: Literal["stdio", "streamable_http"] = "stdio"
    endpoint: str = ""
    vault_key: str = ""
    token_prefix: str = ""
    setup_url: str = ""
    requested_permissions: List[str] = Field(default_factory=list)
    handoff_note: str = ""
    env: Dict[str, str] = Field(default_factory=dict)


class McpTokenSaveRequest(BaseModel):
    token: str = Field(min_length=4, max_length=512)
