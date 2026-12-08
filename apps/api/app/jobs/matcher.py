from __future__ import annotations

from typing import Any, Dict, List

from app.jobs.search_engine import extract_skills_from_text


def score_job_against_profile(
    job: Dict[str, Any],
    profile: Dict[str, Any],
    skills: List[Dict[str, Any]],
    projects: List[Dict[str, Any]],
    experience: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute an explainable match score using strictly verified user profile facts."""
    user_skill_names = {s.get("name", "").lower().strip() for s in skills if s.get("name")}
    for proj in projects:
        for tech in proj.get("tech_stack", []):
            user_skill_names.add(str(tech).lower().strip())

    job_skills = [s.lower().strip() for s in (job.get("required_skills") or [])]
    if not job_skills:
        job_skills = extract_skills_from_text(f"{job.get('title', '')} {job.get('description', '')}")

    matched_skills = sorted({s for s in job_skills if s in user_skill_names})
    missing_skills = sorted({s for s in job_skills if s not in user_skill_names})

    if job_skills:
        skill_score = (len(matched_skills) / len(set(job_skills))) * 100.0
    else:
        skill_score = 55.0 if user_skill_names else 30.0

    # Role title alignment
    job_title_lower = (job.get("title") or "").lower()
    target_roles = [r.lower().strip() for r in profile.get("target_roles", [])]
    role_score = 40.0
    for tr in target_roles:
        tr_words = [w for w in tr.split() if len(w) > 2]
        if tr in job_title_lower or (tr_words and any(w in job_title_lower for w in tr_words)):
            role_score = 95.0
            break

    # Project & experience evidence score
    evidence_items: List[str] = []
    for proj in projects:
        p_text = f"{proj.get('name', '')} {proj.get('description', '')} {' '.join(proj.get('tech_stack', []))}".lower()
        overlap = [s for s in matched_skills if s in p_text]
        if overlap:
            evidence_items.append(f"Project '{proj.get('name')}' demonstrates {', '.join(overlap)}")
    for exp in experience:
        e_text = f"{exp.get('role', '')} {exp.get('company', '')} {exp.get('summary', '')}".lower()
        overlap = [s for s in matched_skills if s in e_text]
        if overlap:
            evidence_items.append(f"Experience '{exp.get('role')} @ {exp.get('company')}' uses {', '.join(overlap)}")

    evidence_score = min(100.0, 35.0 + len(evidence_items) * 20.0) if (projects or experience) else 25.0

    # Location / remote preference alignment
    pref_locs = [l.lower() for l in profile.get("preferred_locations", [])]
    job_loc = f"{job.get('location', '')} {job.get('work_mode', '')}".lower()
    loc_score = 80.0
    if pref_locs:
        if any(pl in job_loc for pl in pref_locs) or "remote" in job_loc:
            loc_score = 95.0
        else:
            loc_score = 55.0

    overall = round(
        0.45 * skill_score + 0.25 * role_score + 0.20 * evidence_score + 0.10 * loc_score,
        1,
    )

    return {
        "overall_score": overall,
        "dimensions": {
            "skills": round(skill_score, 1),
            "role_alignment": round(role_score, 1),
            "project_evidence": round(evidence_score, 1),
            "location_preference": round(loc_score, 1),
        },
        "matched_skills": matched_skills,
        "missing_skills": missing_skills,
        "matching_evidence": evidence_items,
        "note": "Estimate based strictly on verified profile data; review missing requirements before applying.",
    }
