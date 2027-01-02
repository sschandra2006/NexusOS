from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any, Dict, List
from app.core.security import is_true_loopback_request
from app.core.hooks import pre_dispatch_block_check, redact_secrets
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, select

from app.deps import AppContainer, get_container, get_session
from app.models.db import LinkedInProfileDraft, RemoteCommand, utc_now_iso
from app.models.schemas import AntigravityDispatchRequest, LinkedInProfileDraftRequest

router = APIRouter(prefix="/api", tags=["antigravity-linkedin"])


def _run_agy(args: List[str], timeout: int = 10) -> Dict[str, Any]:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        return {"installed": False, "stdout": "", "stderr": "agy CLI not found on PATH"}
    try:
        proc = subprocess.run([agy_bin, *args], capture_output=True, text=True, timeout=timeout)
        return {
            "installed": True,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
        }
    except Exception as exc:
        return {"installed": True, "returncode": -1, "stdout": "", "stderr": str(exc)}


@router.get("/antigravity/status")
def antigravity_status(container: AppContainer = Depends(get_container)) -> Dict[str, Any]:
    ver = _run_agy(["--version"])
    rc = _run_agy(["remote-control", "status"])
    return {
        "agy_installed": ver.get("installed", False),
        "agy_version": ver.get("stdout", ""),
        "remote_control_status": rc.get("stdout") or rc.get("stderr") or "unknown",
        "phone_url": "https://antigravity.google.com",
        "remote_token_configured": bool(container.settings.nexus_remote_token),
        "browser_profiles": container.browser.status(),
    }


@router.post("/antigravity/remote-control/{action}")
def control_remote_daemon(
    action: str,
    request: Request,
    instance_name: str = "NEXUS-PC",
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    if not is_true_loopback_request(request) or request.headers.get("Authorization"):
        raise HTTPException(status_code=403, detail="Remote-control daemon management is localhost-only.")
    if action not in {"start", "stop", "status"}:
        return {"error": "Action must be start, stop, or status."}
    safe_name = "".join(ch for ch in instance_name if ch.isalnum() or ch in "-_ ")[:40].strip() or "NEXUS-PC"
    args = ["remote-control", action]
    if action == "start":
        args += ["--name", safe_name, "--session"]
    res = _run_agy(args, timeout=15)
    container.vault.append_audit("antigravity_remote_control", {"action": action, "returncode": res.get("returncode")})
    return res


@router.get("/antigravity/commands")
def list_remote_commands(session: Session = Depends(get_session)) -> List[RemoteCommand]:
    return list(session.exec(select(RemoteCommand).order_by(RemoteCommand.id.desc())).all())


@router.post("/antigravity/dispatch")
def dispatch_project_task(
    payload: AntigravityDispatchRequest,
    request: Request,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    is_remote = not is_true_loopback_request(request) or bool(request.headers.get("Authorization"))
    resolved_dir = payload.target_project
    mode = payload.mode
    if is_remote:
        blk = pre_dispatch_block_check(payload.command_text)
        if not blk.allowed:
            raise HTTPException(status_code=403, detail=blk.reason)
        if not payload.target_project:
            raise HTTPException(status_code=403, detail="Remote dispatch requires an enabled project ID from projects_registry.json.")
        spec = container.projects_registry.get(payload.target_project)
        if not spec or not spec.get("local_path"):
            raise HTTPException(status_code=403, detail="Remote dispatch requires an enabled project ID from projects_registry.json.")
        resolved_dir = str(spec["local_path"])
        if not container.settings.nexus_remote_agy_allow_edits:
            mode = "plan"

    cmd_row = RemoteCommand(
        source="nexus_mobile" if is_remote else "nexus_ui",
        command_text=payload.command_text,
        target_project=payload.target_project,
        status="queued",
    )
    session.add(cmd_row)
    session.commit()
    session.refresh(cmd_row)

    if payload.execute:
        args = ["-p", payload.command_text, "--mode", mode, "--output-format", "text"]
        if resolved_dir:
            args += ["--add-dir", resolved_dir]
        res = _run_agy(args, timeout=int(container.settings.nexus_remote_agy_timeout_sec if is_remote else 60))
        raw_summary = (res.get("stdout") or res.get("stderr") or "")[:2000]
        cmd_row.status = "completed" if res.get("returncode") == 0 else "failed"
        cmd_row.result_summary = redact_secrets(raw_summary)[0] if is_remote else raw_summary
        cmd_row.finished_at = utc_now_iso()
        session.add(cmd_row)
        session.commit()
        session.refresh(cmd_row)

    return {
        "id": cmd_row.id,
        "status": cmd_row.status,
        "result_summary": cmd_row.result_summary,
        "command_text": cmd_row.command_text,
    }


@router.get("/linkedin/profile-drafts")
def list_linkedin_profile_drafts(session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    rows = list(session.exec(select(LinkedInProfileDraft).order_by(LinkedInProfileDraft.id.desc())).all())
    return [
        {
            "id": r.id,
            "target_role": r.target_role,
            "headline": r.headline,
            "about_bio": r.about_bio,
            "experience_bullets": json.loads(r.experience_bullets_json or "[]"),
            "skills_list": json.loads(r.skills_list_json or "[]"),
            "status": r.status,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/linkedin/profile-draft")
def generate_linkedin_profile_draft(
    payload: LinkedInProfileDraftRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    profile = container.vault.read_json("profile/profile.json", {})
    skills = [s.get("name", "") for s in container.vault.read_json("profile/skills.json", []) if s.get("name")]
    projects = container.vault.read_json("profile/projects.json", [])
    target = payload.target_role or (profile.get("target_roles") or ["Software & AI Engineer"])[0]

    headline = f"{target} | {' · '.join(skills[:4]) or 'Building practical software & AI systems'}"
    about_bio = (
        profile.get("summary")
        or f"I am focused on {target}, building reliable software and AI projects grounded in real-world problem solving."
    )
    if payload.focus_notes:
        about_bio = f"{about_bio}\n\nFocus: {payload.focus_notes}"
    exp_bullets = [
        f"Built {p.get('name', 'Project')}: {p.get('description', '')[:160]}"
        for p in projects[:4]
    ]

    res = container.llm.generate(
        prompt=(
            f"Draft a crisp LinkedIn Headline (max 200 chars) and About/Bio grounded ONLY in these verified facts:\n"
            f"Target role: {target}\nProfile: {json.dumps(profile)}\nSkills: {skills[:15]}\n"
            f"Projects: {[p.get('name') + ': ' + p.get('description', '')[:120] for p in projects[:5]]}\n"
            f"Focus notes: {payload.focus_notes}"
        ),
        system_prompt="Do not invent companies, metrics, or skills. Output clean copy ready to paste into LinkedIn.",
        fallback_text=about_bio,
    )

    row = LinkedInProfileDraft(
        target_role=target,
        headline=headline[:220],
        about_bio=res["text"][:2500],
        experience_bullets_json=json.dumps(exp_bullets, ensure_ascii=False),
        skills_list_json=json.dumps(skills[:20], ensure_ascii=False),
        source_refs_json=json.dumps(["vault:profile", "vault:skills", "vault:projects"]),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return {
        "id": row.id,
        "target_role": row.target_role,
        "headline": row.headline,
        "about_bio": row.about_bio,
        "experience_bullets": exp_bullets,
        "skills_list": skills[:20],
        "provider": res["provider"],
        "handoff_url": "https://www.linkedin.com/in/",
        "note": "LinkedIn's official API does not allow automated bio/headline edits — copy this verified draft or paste via your supervised browser tab.",
    }
