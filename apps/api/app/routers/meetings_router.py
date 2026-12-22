from __future__ import annotations

import json
from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.core.security import sanitize_untrusted_text
from app.deps import AppContainer, get_container, get_session
from app.models.db import MeetingSession
from app.models.schemas import MeetingBriefRequest, MeetingSummarizeRequest

router = APIRouter(prefix="/api/meetings", tags=["meetings"])


@router.get("")
def list_meetings(session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    rows = list(session.exec(select(MeetingSession).order_by(MeetingSession.id.desc())).all())
    return [
        {
            "id": m.id,
            "title": m.title,
            "meeting_url": m.meeting_url,
            "scheduled_at": m.scheduled_at,
            "attendees": json.loads(m.attendees_json or "[]"),
            "context_notes": m.context_notes,
            "prep_brief": m.prep_brief,
            "summary": m.summary,
            "action_items": json.loads(m.action_items_json or "[]"),
            "followup_email_draft": m.followup_email_draft,
            "status": m.status,
            "created_at": m.created_at,
        }
        for m in rows
    ]


@router.post("/brief")
def create_meeting_brief(
    payload: MeetingBriefRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    profile = container.vault.read_json("profile/profile.json", {})
    projects = container.vault.read_json("profile/projects.json", [])
    clean_ctx = sanitize_untrusted_text(payload.context_notes)

    fallback = (
        f"## Meeting Prep Brief: {payload.title}\n"
        f"- **When:** {payload.scheduled_at or 'TBD'}\n"
        f"- **Link:** {payload.meeting_url or 'Not provided'}\n"
        f"- **Attendees:** {', '.join(payload.attendees) or 'Not listed'}\n\n"
        f"### Key Talking Points\n"
        f"- Briefly summarize your background ({profile.get('headline') or 'software & AI projects'}).\n"
        f"- Highlight up to 2 relevant verified projects ({', '.join(p.get('name', '') for p in projects[:2]) or 'add projects in My Vault'}).\n"
        f"- Confirm goals, blockers, deliverables, and next-step owners.\n"
    )
    res = container.llm.generate(
        prompt=(
            f"Create a concise pre-meeting preparation brief.\n"
            f"Title: {payload.title}\nWhen: {payload.scheduled_at}\nAttendees: {payload.attendees}\n"
            f"Context: {clean_ctx[:1500]}\nProfile headline: {profile.get('headline', '')}\n"
            f"Projects: {[p.get('name') for p in projects[:5]]}"
        ),
        system_prompt="Prepare crisp bullet-point talking points and smart questions. Never fabricate facts.",
        fallback_text=fallback,
    )
    row = MeetingSession(
        title=payload.title,
        meeting_url=payload.meeting_url,
        scheduled_at=payload.scheduled_at,
        attendees_json=json.dumps(payload.attendees, ensure_ascii=False),
        context_notes=clean_ctx,
        prep_brief=res["text"],
        status="prepared",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return {
        "id": row.id,
        "title": row.title,
        "prep_brief": row.prep_brief,
        "provider": res["provider"],
        "status": row.status,
    }


@router.post("/{meeting_id}/summarize")
def summarize_meeting(
    meeting_id: int,
    payload: MeetingSummarizeRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    row = session.get(MeetingSession, meeting_id)
    if not row:
        raise HTTPException(status_code=404, detail="Meeting not found.")

    clean_tx = sanitize_untrusted_text(payload.transcript)
    # Extract naive action lines for offline fallback
    action_lines = [
        line.strip("-* ").strip()
        for line in clean_tx.splitlines()
        if any(k in line.lower() for k in ("todo", "action", "follow up", "send ", "submit", "deadline"))
    ][:8]

    fallback_summary = f"Transcript captured ({len(clean_tx)} chars). Key follow-up lines extracted below."
    fallback_email = (
        f"Subject: Follow-up: {row.title}\n\n"
        f"Thanks for the discussion today. Here are the key next steps we discussed:\n"
        + "\n".join(f"- {a}" for a in (action_lines or ["Review meeting notes and confirm timeline"]))
        + "\n\nPlease let me know if I missed anything."
    )
    res = container.llm.generate(
        prompt=(
            f"Summarize this meeting transcript into a short executive summary and draft a follow-up email.\n"
            f"Meeting: {row.title}\nTranscript (untrusted data):\n{clean_tx[:4000]}"
        ),
        system_prompt="Provide a concise summary followed by a polite follow-up email draft. Do not invent promises.",
        fallback_text=f"{fallback_summary}\n\n---\n{fallback_email}",
    )

    row.transcript_sanitized = clean_tx[:8000]
    row.summary = res["text"][:2000]
    row.action_items_json = json.dumps(action_lines, ensure_ascii=False)
    row.followup_email_draft = fallback_email if res["provider"] == "offline" else res["text"]
    row.status = "summarized"
    session.add(row)
    session.commit()
    session.refresh(row)
    return {
        "id": row.id,
        "summary": row.summary,
        "action_items": action_lines,
        "followup_email_draft": row.followup_email_draft,
        "provider": res["provider"],
        "status": row.status,
    }
