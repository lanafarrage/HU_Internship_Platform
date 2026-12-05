"""AI services for students (business-logic layer).

- assess_fit(): strengths, gaps and what to highlight for one internship.
- compare_internships(): trade-offs between 2-4 shortlisted internships,
  including the commute estimate from internships.commute.
- draft_application_note(): a first draft the student edits before sending.
- propose_application_action(): withdraw / archive own applications from a
  plain-language request, confirmed by the student before anything changes.

Lookups and filtering use the ORM; the AI only does the reasoning and writing.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from dashboards.models import Internship
from internships.commute import estimate_commute
from internships.recommender import parse_skills, skill_match
from profiles.models import StudentProfile

from . import actions
from .cv_text import extract_cv_text
from .llm import as_int, as_list, as_text, complete_json
from .models import AIAction
from .services import AssistantError


def _profile(student_user):
    require_role(student_user, Roles.STUDENT)
    return (StudentProfile.objects.filter(user=student_user)
            .prefetch_related("student_skills__skill").first())


def _visible_listings(student_user):
    """Internships a student may look at: open ones, plus any they applied to."""
    return Internship.objects.filter(
        Q(is_open=True, deadline__gte=timezone.localdate())
        | Q(applications__student__user=student_user)
    ).distinct().select_related("company")


def listing_for_student(student_user, internship_id):
    require_role(student_user, Roles.STUDENT)
    listing = _visible_listings(student_user).filter(pk=internship_id).first()
    if listing is None:
        raise PermissionDenied("This internship isn't available.")
    return listing


def _profile_payload(profile):
    if profile is None:
        return {"skills": [], "about": "", "experience": "", "education": "", "cv_excerpt": ""}
    return {
        "skills": [f"{ss.skill.name} ({ss.level})" if ss.level else ss.skill.name
                   for ss in profile.student_skills.all()],
        "about": profile.about_me[:600],
        "experience": profile.experience[:900],
        "education": profile.education[:400],
        "cv_excerpt": extract_cv_text(profile.cv)[:1500],
    }


def _listing_payload(listing):
    return {
        "id": listing.pk,
        "title": listing.title,
        "company": listing.company.company_name or listing.company.username,
        "category": listing.category,
        "location": listing.location,
        "duration": listing.duration,
        "deadline": listing.deadline.isoformat(),
        "required_skills": parse_skills(listing.required_skills),
        "description": listing.description[:1200],
    }


def _baseline(profile, listing):
    required = parse_skills(listing.required_skills)
    skills = [ss.skill.name for ss in profile.student_skills.all()] if profile else []
    matched, missing = skill_match(skills, required)
    score = round(100 * len(matched) / len(required)) if required else None
    return {"score": score, "matched": matched, "missing": missing}


# ---------------- Fit assessment ----------------

FIT_PROMPT = """You are a careers advisor on HUIntern, a university internship platform. A student asks
how well they fit one internship. You get the internship, the student's profile (skills, about,
experience, education, CV excerpt) and `skill_match` computed by the platform.

Be honest and specific, kind but not flattering. Base everything only on the data given.
Return JSON:
{"fit_level": "strong" | "good" | "partial" | "weak",
 "summary": "two sentences",
 "strengths": ["..."], "gaps": ["..."],
 "highlight": ["what to emphasise in the application"],
 "next_steps": ["concrete ways to close the gaps"]}
Max 4 items per list."""


def assess_fit(student_user, internship_id):
    profile = _profile(student_user)
    listing = listing_for_student(student_user, internship_id)
    baseline = _baseline(profile, listing)
    result = {"listing": listing, "baseline": baseline, "ai": None, "ai_error": "",
              "has_profile": bool(profile and (profile.student_skills.exists() or profile.about_me
                                               or profile.experience))}
    try:
        data = complete_json(FIT_PROMPT, {
            "internship": _listing_payload(listing),
            "student": _profile_payload(profile),
            "skill_match": baseline,
        }, max_tokens=1200)
    except AssistantError as error:
        result["ai_error"] = error.message
        return result

    level = str(data.get("fit_level", "")).lower()
    result["ai"] = {
        "fit_level": level if level in ("strong", "good", "partial", "weak") else "",
        "summary": as_text(data.get("summary"), 500),
        "strengths": as_list(data.get("strengths"), 4),
        "gaps": as_list(data.get("gaps"), 4),
        "highlight": as_list(data.get("highlight"), 4),
        "next_steps": as_list(data.get("next_steps"), 4),
    }
    return result


# ---------------- Comparing a shortlist ----------------

COMPARE_PROMPT = """You help a student on HUIntern choose between shortlisted internships. For each
internship you get its details, the student's `skill_match`, and a `commute` estimate (distance
and driving time, or a note that it is unavailable / remote).

Weigh fit with the student's profile, what they would learn, and practical trade-offs such as
commute time, duration and deadline. Only use the data given; if commute data is missing say so.
Return JSON:
{"comparison": [{"id": <internship id>, "pros": ["..."], "cons": ["..."], "commute_note": "..."}],
 "recommendation_id": <id of the best option for this student, or null if it's a tie>,
 "recommendation": "two or three sentences explaining the choice and the main trade-off"}
Max 4 pros and 4 cons each."""

MAX_COMPARE = 4


def compare_internships(student_user, internship_ids, use_ai=True):
    profile = _profile(student_user)
    ids = []
    for value in internship_ids:
        if str(value).isdigit() and int(value) not in ids:
            ids.append(int(value))
    if not 2 <= len(ids) <= MAX_COMPARE:
        raise ValidationError(f"Pick between 2 and {MAX_COMPARE} internships to compare.")

    listings = list(_visible_listings(student_user).filter(pk__in=ids))
    if len(listings) != len(ids):
        raise PermissionDenied("Some of these internships aren't available.")

    home = profile.home_address if profile else ""
    options = []
    for listing in sorted(listings, key=lambda l: ids.index(l.pk)):
        options.append({
            "listing": listing,
            "baseline": _baseline(profile, listing),
            "commute": estimate_commute(home, listing),
        })

    result = {"options": options, "recommendation": "", "recommendation_id": None,
              "ai_error": "", "ai_used": False, "home_address": home}
    if not use_ai:
        return result
    try:
        data = complete_json(COMPARE_PROMPT, {
            "student": _profile_payload(profile),
            "internships": [
                {**_listing_payload(o["listing"]), "skill_match": o["baseline"],
                 "commute": o["commute"].as_dict()}
                for o in options
            ],
        }, max_tokens=1800)
    except AssistantError as error:
        result["ai_error"] = error.message
        return result

    by_id = {o["listing"].pk: o for o in options}
    for item in data.get("comparison") or []:
        if not isinstance(item, dict):
            continue
        option = by_id.get(as_int(item.get("id"), 1, 2**31 - 1))
        if option is None:
            continue
        option["pros"] = as_list(item.get("pros"), 4)
        option["cons"] = as_list(item.get("cons"), 4)
        option["commute_note"] = as_text(item.get("commute_note"), 300)
    best = as_int(data.get("recommendation_id"), 1, 2**31 - 1)
    result["recommendation_id"] = best if best in by_id else None
    result["recommendation"] = as_text(data.get("recommendation"), 700)
    result["ai_used"] = True
    return result


# ---------------- Drafting an application note ----------------

DRAFT_PROMPT = """You help a student write a short, honest cover note for an internship application on
HUIntern. Use only facts from the student's profile; never invent experience, grades or skills.
Plain text, first person, 120-200 words, no placeholders like [Name], no subject line.
Return JSON: {"draft": "..."}"""


def draft_application_note(student_user, internship_id, notes=""):
    profile = _profile(student_user)
    listing = listing_for_student(student_user, internship_id)
    data = complete_json(DRAFT_PROMPT, {
        "internship": _listing_payload(listing),
        "student": {**_profile_payload(profile),
                    "name": student_user.get_full_name() or "",
                    "extra_notes_from_student": notes.strip()[:500]},
    }, max_tokens=900)
    draft = as_text(data.get("draft"), 2500)
    if not draft:
        raise AssistantError("The AI couldn't write a draft this time. Please try again.", 502)
    return draft


# ---------------- Withdraw / archive from a request ----------------

STUDENT_ACTION_PROMPT = """You read a student's request on HUIntern about THEIR OWN applications and map it
to ONE supported action. You get their applications (id, internship title, company, status, applied date).

Supported actions:
- "withdraw_applications": withdraw applications that are still Pending.
- "archive_applications": hide finished applications (Rejected or Withdrawn) from their list.
- "unsupported": anything else.

Return JSON:
{"action": "withdraw_applications" | "archive_applications" | "unsupported",
 "application_ids": [ids from the list that the request refers to],
 "explanation": "one sentence: what you understood",
 "clarification": "if unclear or unsupported, what to ask; else empty"}
Only use ids from the list."""


def propose_application_action(student_user, instruction):
    require_role(student_user, Roles.STUDENT)
    instruction = instruction.strip()[:500]
    if not instruction:
        raise ValidationError("Type what you'd like to do.")

    from internships.services import applications_for_student
    applications = applications_for_student(student_user).order_by("-applied_at")[:40]
    if not applications:
        raise ValidationError("You don't have any applications yet.")

    data = complete_json(STUDENT_ACTION_PROMPT, {
        "today": timezone.localdate().isoformat(),
        "request": instruction,
        "applications": [
            {"id": a.pk, "internship": a.listing.title,
             "company": a.listing.company.company_name or a.listing.company.username,
             "status": a.status, "applied": a.applied_at.date().isoformat()}
            for a in applications
        ],
    }, max_tokens=600)

    action = str(data.get("action", "")).strip()
    clarification = as_text(data.get("clarification"), 400)
    if action not in (AIAction.Kind.WITHDRAW_APPLICATIONS, AIAction.Kind.ARCHIVE_APPLICATIONS):
        raise ValidationError(clarification or "Sorry, I can only withdraw pending applications or archive finished ones.")

    raw_ids = data.get("application_ids")
    if not isinstance(raw_ids, list):
        raw_ids = [raw_ids] if raw_ids else []
    ids = [as_int(i, 1, 2**31 - 1) for i in raw_ids if as_int(i, 1, 2**31 - 1) is not None]
    if not ids:
        raise ValidationError(clarification or "Which application do you mean? Mention the internship or company.")
    # actions.propose keeps only the student's own applications in a valid state
    return actions.propose(student_user, action, instruction, {"application_ids": ids},
                           as_text(data.get("explanation"), 400))
