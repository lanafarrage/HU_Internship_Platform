"""AI services for company representatives (business-logic layer).

- rank_applicants(): reasons about how well each applicant fits a listing.
- propose_recruitment_action(): turns a plain-language request into a scoped
  action on the company's own records, which the user must confirm.

Rules (the professor's rule):
- All lookups, filtering and ownership checks are normal ORM queries.
  The AI is only called for judgement (ranking, reading a request).
- Applicants are sent to the AI as anonymous refs (C1, C2...), never by name.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from dashboards.models import Internship
from internships.models import InternshipApplication
from internships.recommender import parse_skills, skill_match

from . import actions
from .cv_text import extract_cv_text
from .llm import as_int, as_list, as_text, complete_json
from .models import AIAction
from .services import AssistantError

MAX_CANDIDATES = 20


def _own_listing(company_user, internship_id):
    require_role(company_user, Roles.COMPANY_REP)
    listing = Internship.objects.filter(pk=internship_id, company=company_user).first()
    if listing is None:
        raise PermissionDenied("You can only use AI tools on your own listings.")
    return listing


# ---------------- Ranking ----------------

RANK_PROMPT = """You help a company representative on HUIntern, a university internship platform,
shortlist applicants for one internship. You get the internship and a list of anonymous
candidates (ref C1, C2...) with their skills, profile, cover letter and CV excerpt, plus a
`skill_match_percent` that the platform calculated by exact skill matching.

Judge each candidate's fit for THIS internship's requirements. Consider transferable and
related skills, relevant experience and education, and the cover letter. Do not judge on
name, gender, nationality, age or anything not related to the job.

Return JSON:
{"ranking": [{"ref": "C1", "fit_score": 0-100, "strengths": ["..."], "gaps": ["..."],
              "summary": "one sentence"}],
 "advice": "one or two sentences for the recruiter about the shortlist"}
Include every candidate exactly once, best fit first. Keep strengths and gaps short
(max 4 each), concrete, and based only on the data given."""


def _candidate_rows(listing):
    required = parse_skills(listing.required_skills)
    applications = (
        InternshipApplication.objects
        .filter(listing=listing, status__in=["Pending", "Interview", "Accepted"])
        .select_related("student")
        .prefetch_related("student__student_skills__skill")
        .order_by("applied_at")
    )
    rows = []
    for application in applications:
        profile = application.student
        skills = [(ss.skill.name, ss.level) for ss in profile.student_skills.all()]
        matched, missing = skill_match([name for name, _ in skills], required)
        rows.append({
            "application": application,
            "baseline": round(100 * len(matched) / len(required)) if required else None,
            "matched": matched,
            "missing": missing,
            "skills": skills,
        })
    # Best baseline first so that, if we must cut the list, we keep the strongest
    rows.sort(key=lambda r: (r["baseline"] is None, -(r["baseline"] or 0)))
    return required, rows


def rank_applicants(company_user, internship_id, use_ai=True):
    """Returns {"listing", "rows", "advice", "ai_used", "ai_error", "truncated"}.

    Each row: application, baseline (skill-match %), fit_score, strengths, gaps, summary.
    With use_ai=False, or if the AI is unavailable, rows keep the skill-match order.
    """
    listing = _own_listing(company_user, internship_id)
    required, rows = _candidate_rows(listing)
    for row in rows:
        row["fit_score"] = row["baseline"]
    result = {"listing": listing, "rows": rows, "advice": "", "ai_used": False, "ai_error": "",
              "max_candidates": MAX_CANDIDATES,
              "truncated": max(0, len(rows) - MAX_CANDIDATES) if use_ai else 0}
    if not rows or not use_ai:
        return result

    considered = rows[:MAX_CANDIDATES]
    refs = {f"C{i}": row for i, row in enumerate(considered, start=1)}
    payload = {
        "internship": {
            "title": listing.title,
            "category": listing.category,
            "description": listing.description[:1500],
            "required_skills": required,
            "duration": listing.duration,
        },
        "candidates": [
            {
                "ref": ref,
                "skill_match_percent": row["baseline"],
                "required_skills_matched": row["matched"],
                "required_skills_missing": row["missing"],
                "skills": [f"{n} ({lvl})" if lvl else n for n, lvl in row["skills"]],
                "about": row["application"].student.about_me[:600],
                "experience": row["application"].student.experience[:800],
                "education": row["application"].student.education[:400],
                "cover_letter": (row["application"].cover_letter or "")[:800],
                "cv_excerpt": extract_cv_text(row["application"].student.cv)[:1200],
            }
            for ref, row in refs.items()
        ],
    }

    try:
        data = complete_json(RANK_PROMPT, payload, max_tokens=2500)
    except AssistantError as error:
        result["ai_error"] = error.message
        return result

    seen = []
    for item in data.get("ranking") or []:
        if not isinstance(item, dict):
            continue
        row = refs.get(str(item.get("ref", "")).strip())
        if row is None or row in seen:
            continue           # ignore refs the AI invented or repeated
        row["fit_score"] = as_int(item.get("fit_score"), 0, 100, row["baseline"])
        row["strengths"] = as_list(item.get("strengths"), 4)
        row["gaps"] = as_list(item.get("gaps"), 4)
        row["summary"] = as_text(item.get("summary"), 300)
        seen.append(row)

    # Anyone the AI skipped keeps their skill-match score, after the AI's ranking
    rest = [r for r in rows if r not in seen]
    result.update(rows=seen + rest, advice=as_text(data.get("advice"), 500), ai_used=bool(seen))
    return result


# ---------------- Natural-language recruitment actions ----------------

COMPANY_ACTION_PROMPT = """You read a company representative's request on HUIntern and map it to ONE
supported action on their own internship listings. You get their listings (id, title, open or
closed, pending applicant count) and today's date.

Supported actions:
- "reject_applicants": reject pending applicants of one listing. Use "count" for "the N latest /
  most recent / last N" (most recent applications first), or null to reject ALL pending applicants.
  "Remove", "decline" or "turn down" applicants also means reject (records are kept, the students
  see the status Rejected).
- "close_listing": close / archive / unpublish one listing so students can no longer apply.
- "unsupported": anything else (accepting, deleting, emailing, editing, several actions at once...).

Return JSON:
{"action": "reject_applicants" | "close_listing" | "unsupported",
 "internship_id": <id from the list or null>,
 "count": <positive integer or null>,
 "explanation": "one sentence: what you understood",
 "clarification": "if the listing is ambiguous or the request unsupported, what to ask the user; else empty"}
Only use internship ids from the list. If more than one listing could match, use null and ask."""


def propose_recruitment_action(company_user, instruction):
    """Read the request with the AI, then build a proposal (nothing changes yet).

    Returns an AIAction, or raises ValidationError with a message for the user.
    """
    require_role(company_user, Roles.COMPANY_REP)
    instruction = instruction.strip()[:500]
    if not instruction:
        raise ValidationError("Type what you'd like to do.")

    listings = Internship.objects.filter(company=company_user).annotate(
        pending=Count("applications", filter=Q(applications__status="Pending"))).order_by("-created_at")
    payload = {
        "today": timezone.localdate().isoformat(),
        "request": instruction,
        "listings": [{"id": l.pk, "title": l.title, "open": l.is_open, "pending_applicants": l.pending}
                     for l in listings[:40]],
    }
    if not payload["listings"]:
        raise ValidationError("You don't have any internship listings yet.")

    data = complete_json(COMPANY_ACTION_PROMPT, payload, max_tokens=600)
    action = str(data.get("action", "")).strip()
    explanation = as_text(data.get("explanation"), 400)
    clarification = as_text(data.get("clarification"), 400)

    if action not in (AIAction.Kind.REJECT_APPLICANTS, AIAction.Kind.CLOSE_LISTING):
        raise ValidationError(clarification or "Sorry, I can only reject pending applicants or close a listing.")

    internship_id = as_int(data.get("internship_id"), 1, 2**31 - 1)
    if internship_id is None:
        raise ValidationError(clarification or "Which internship do you mean? Please include part of its title.")

    params = {"internship_id": internship_id}
    if action == AIAction.Kind.REJECT_APPLICANTS:
        params["count"] = as_int(data.get("count"), 1, actions.MAX_TARGETS)
    # actions.propose re-checks that the listing is this company's and finds the exact records
    return actions.propose(company_user, action, instruction, params, explanation)
