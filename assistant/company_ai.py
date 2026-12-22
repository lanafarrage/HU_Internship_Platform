"""AI services for company representatives (business-logic layer).

- rank_applicants(): reasons about how well each applicant fits a listing.
- propose_recruitment_action(): turns a plain-language request into a scoped
  action on the company's own records, which the user must confirm.

Rules (the professor's rule):
- All lookups, filtering and ownership checks are normal ORM queries.
  The AI is only called for judgement (ranking, reading a request).
- Applicants are sent to the AI as anonymous refs (C1, C2...), never by name.
"""
import re
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from dashboards.models import Internship
from internships.models import InternshipApplication
from internships.recommender import parse_skills, skill_match

from . import actions
from .llm import as_int, as_list, as_text, complete_json
from .models import AIAction
from .services import AssistantError

MAX_CANDIDATES = 20


def _own_listing(company_user, internship_id):
    require_role(company_user, Roles.COMPANY_REP)
    lookup = {"public_id": internship_id} if isinstance(internship_id, UUID) else {"pk": internship_id}
    listing = Internship.objects.filter(company=company_user, removed_at__isnull=True, **lookup).first()
    if listing is None:
        raise PermissionDenied("You can only use AI tools on your own listings.")
    return listing


# ---------------- Ranking ----------------

RANK_PROMPT = """You help a company representative on HUIntern, a university internship platform,
shortlist applicants for one internship. You get the internship and a list of anonymous
candidates (ref C1, C2...) with their skills and a
`skill_match_percent` that the platform calculated by exact skill matching.

Judge each candidate's fit for THIS internship's requirements. Consider transferable and
related skills and skill levels. Do not judge on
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

COMPANY_ACTION_PROMPT = """Map the request to one action on one of the supplied company listings.
Supported actions:
- reject_applicants: reject undecided applicants. Use a count for the N latest, or null for all remaining.
- accept_applicants: accept named applicants.
- decide_applicants: accept a specified number selected by skill match ("selection": "skill")
  or recency ("selection": "latest"). Set reject_remaining to true only when explicitly asked
  to reject the rest. Use scope "company" only when explicitly asked to work across all listings.
  For unsupported constraints, ask for clarification rather than dropping them.
- reset_applicants: move named applicants back to Pending.
- delete_applicants: remove named applications or a specified number of the latest from the company's applicant lists.
  If the request explicitly says to use all their listings, return null internship_id and scope "company".
  If they mention a listing, return its ID. Never fall back to company scope for an unknown listing.
- close_listing: close, lock, archive or unpublish a listing.
- reopen_listing: reopen, unlock or republish a closed listing.
- delete_listing: remove one listing from the portal, only when explicitly requested.
- rank_applicants: rank applicants by skill match.
- unsupported: ambiguous requests or actions not listed here.

Return JSON with action, internship_id, scope ("listing" or "company"), count (a positive integer or null), selection ("skill" or "latest"), reject_remaining (true or false), explanation, and clarification.
Use a listing ID from the supplied list internally. If clarification is needed, ask for the
listing title or category. Never ask the user for listing IDs.
Named applicants are replaced with ApplicantRef markers. The server resolves them locally."""


_COMPANY_ACTIONS = {
    AIAction.Kind.DECIDE_APPLICANTS,
    AIAction.Kind.REJECT_APPLICANTS, AIAction.Kind.ACCEPT_APPLICANTS, AIAction.Kind.RESET_APPLICANTS,
    AIAction.Kind.DELETE_APPLICANTS, AIAction.Kind.CLOSE_LISTING, AIAction.Kind.DELETE_LISTING, AIAction.Kind.REOPEN_LISTING,
    "rank_applicants",
}
_APPLICANT_ACTIONS = {
    AIAction.Kind.REJECT_APPLICANTS, AIAction.Kind.ACCEPT_APPLICANTS,
    AIAction.Kind.RESET_APPLICANTS, AIAction.Kind.DELETE_APPLICANTS,
}


def _anonymize_names(instruction, candidates):
    names = {}
    for pk, name in candidates:
        if name.strip():
            names.setdefault(name.strip().casefold(), []).append(pk)
    refs = []
    if not names:
        return instruction, refs
    pattern = r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")(?!\w)"

    def replace(match):
        refs.append(names[match.group().casefold()])
        return f"ApplicantRef{len(refs)}"

    return re.sub(pattern, replace, instruction, flags=re.IGNORECASE), refs


_LISTING_VERBS = {
    "delete": AIAction.Kind.DELETE_LISTING,
    "remove": AIAction.Kind.DELETE_LISTING,
    "close": AIAction.Kind.CLOSE_LISTING,
    "lock": AIAction.Kind.CLOSE_LISTING,
    "archive": AIAction.Kind.CLOSE_LISTING,
    "unpublish": AIAction.Kind.CLOSE_LISTING,
    "reopen": AIAction.Kind.REOPEN_LISTING,
    "unlock": AIAction.Kind.REOPEN_LISTING,
    "republish": AIAction.Kind.REOPEN_LISTING,
}


def _bulk_listing_request(instruction):
    verbs = "|".join(_LISTING_VERBS)
    match = re.fullmatch(
        rf"(?:(?:can|could|would) you )?(?:please )?({verbs}) (?:for me )?"
        r"(?:all|every) (?:of )?(?:my |our |the )?"
        r"(?:(?P<keyword>[\w &+-]+?) )?(?:internships?|internship listings?|listings?)"
        r"(?: for me)?[.!?]?",
        instruction, re.IGNORECASE,
    )
    if not match:
        return None
    return _LISTING_VERBS[match[1].casefold()], (match["keyword"] or "").strip()


_REJECT_REST = r"\breject (?:all )?(?:the )?(?:rest|others|remaining(?: applicants?| applications?)?|everyone else)\b"
_NUMBER_WORDS = {word: number for number, word in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1)}


def _selection_listing(company_user, title):
    own = Internship.objects.filter(company=company_user, removed_at__isnull=True)
    title = title.strip().strip('"')
    matches = list(own.filter(title__iexact=title)[:2])
    if not matches:
        title = re.sub(r"\s+internship$", "", title, flags=re.IGNORECASE).strip()
        matches = list(own.filter(title__icontains=title)[:2]) if title else []
    if len(matches) != 1:
        raise ValidationError("Which of your internships should this apply to? Use its listing title.")
    return matches[0].pk


def _ranked_acceptance(company_user, instruction):
    match = re.fullmatch(
        r"(?:(?:can|could|would) you )?(?:please )?accept (?:the |my |our )?"
        r"(?P<basis>top|best|highest-ranked|latest|last|newest|most recent) (?P<count>\d+|"
        + "|".join(_NUMBER_WORDS) +
        r")(?: (?:applicants?|applications?|candidates?))?"
        r"(?: for (?:the )?(?P<before>.+?))?"
        r"(?:(?:,?\s+and|\s*,|\s+then)\s+(?P<reject>" + _REJECT_REST + r"))?"
        r"(?: for (?:the )?(?P<after>.+?))?"
        r"(?: across all (?:my|our) listings)?[.!?]?",
        instruction, re.IGNORECASE,
    )
    if not match:
        return None
    if match["before"] and match["after"]:
        raise ValidationError("Use a single listing title for this decision plan.")
    title = match["before"] or match["after"]
    if title and not match["reject"] and re.search(r"\band (?:reject|accept)\b", title, re.IGNORECASE):
        return None
    count = match["count"].casefold()
    return {
        "internship_id": _selection_listing(company_user, title) if title else None,
        "count": actions.validate_count(_NUMBER_WORDS.get(count, count)),
        "selection": "skill" if match["basis"].casefold() in ("top", "best", "highest-ranked") else "latest",
        "reject_remaining": bool(match["reject"]),
    }


def _propose_decisions(company_user, instruction, params):
    scope = "for the selected listing" if params.get("internship_id") else "across your company's listings"
    basis = ("by required-skill match, with newer applications first when scores tie"
             if params["selection"] == "skill" else "by application date, newest first")
    return actions.propose(company_user, AIAction.Kind.DECIDE_APPLICANTS, instruction, params,
                           f"Eligible undecided applications {scope}, selected {basis}.")


def propose_recruitment_action(company_user, instruction):
    require_role(company_user, Roles.COMPANY_REP)
    instruction = instruction.strip()[:500]
    if not instruction:
        raise ValidationError("Type what you'd like to do.")

    decision = _ranked_acceptance(company_user, instruction)
    if decision is not None:
        return _propose_decisions(company_user, instruction, decision)

    bulk_listing = _bulk_listing_request(instruction)
    if bulk_listing:
        kind, keyword = bulk_listing
        explanation = (
            "Only matching listings your company can remove are included. Listings with placement records are protected."
            if kind == AIAction.Kind.DELETE_LISTING else ""
        )
        return actions.propose(company_user, kind, instruction, {"listing_keyword": keyword}, explanation)

    latest = re.fullmatch(
        r"(?:please |(?:can|could|would) you )?(?:delete|remove) (?:(?:the|my|our) )?"
        r"(?:(?:last|latest|newest|most recent) (\d+)|(\d+) (?:latest|newest|most recent)) "
        r"(?:applicants?|applications?)(?: across all (?:my|our) listings)?[.!?]?",
        instruction, re.IGNORECASE,
    )
    if latest:
        return actions.propose(company_user, AIAction.Kind.DELETE_APPLICANTS, instruction,
                               {"count": actions.validate_count(latest[1] or latest[2])})

    listings = list(Internship.objects.filter(company=company_user, removed_at__isnull=True).annotate(
        pending=Count("applications", filter=Q(applications__status="Pending"))
    ).order_by("-created_at")[:40])
    if not listings:
        raise ValidationError("You don't have any internship listings yet.")

    candidates = InternshipApplication.objects.filter(listing__in=listings).exclude(status="Removed")
    request, refs = _anonymize_names(instruction, candidates.values_list("pk", "student__full_name"))
    data = complete_json(COMPANY_ACTION_PROMPT, {
        "today": timezone.localdate().isoformat(),
        "request": request,
        "listings": [{"id": item.pk, "title": item.title, "open": item.is_open, "pending_applicants": item.pending}
                     for item in listings],
    }, max_tokens=600)
    action = str(data.get("action", "")).strip()
    clarification = as_text(data.get("clarification"), 400)
    if action not in _COMPANY_ACTIONS:
        raise ValidationError(clarification or "Ask to rank applicants, change their status, or manage a listing.")
    internship_id = as_int(data.get("internship_id"), 1, 2**31 - 1)
    company_wide = (action in (AIAction.Kind.DELETE_APPLICANTS, AIAction.Kind.DECIDE_APPLICANTS) and internship_id is None
                    and data.get("scope") == "company"
                    and re.search(r"\bacross all (?:my|our) listings\b", instruction, re.IGNORECASE))
    if not company_wide and internship_id not in {item.pk for item in listings}:
        raise ValidationError(clarification or "Which internship do you mean? Include its title.")
    if clarification:
        raise ValidationError(clarification)
    if (action != AIAction.Kind.DECIDE_APPLICANTS and re.search(r"\baccept\b", instruction, re.IGNORECASE)
            and re.search(_REJECT_REST, instruction, re.IGNORECASE)):
        raise ValidationError("Give a count and how to choose the applicants, such as 'accept the top 3 and reject the rest'.")
    if action == "rank_applicants":
        return {"rank_listing_id": next(item.public_id for item in listings if item.pk == internship_id)}

    params = {"internship_id": internship_id}
    if action == AIAction.Kind.DECIDE_APPLICANTS:
        selection = data.get("selection")
        reject_remaining = data.get("reject_remaining") is True
        if selection not in ("skill", "latest") or reject_remaining != bool(
                re.search(_REJECT_REST, instruction, re.IGNORECASE)):
            raise ValidationError("Specify how to choose the applicants and what to do with the remaining applicants.")
        params.update(count=actions.validate_count(data.get("count")), selection=selection,
                      reject_remaining=reject_remaining)
        return _propose_decisions(company_user, instruction, params)
    if action in _APPLICANT_ACTIONS:
        raw_count = data.get("count")
        if raw_count is not None:
            params["count"] = actions.validate_count(raw_count)
        if refs:
            selected = []
            for ids in refs:
                matching = candidates.filter(pk__in=ids)
                if not company_wide:
                    matching = matching.filter(listing_id=internship_id)
                matches = list(matching.values_list("pk", flat=True))
                if len(matches) != 1:
                    raise ValidationError("An applicant name is ambiguous for this listing. Use the applicant's full name.")
                selected.extend(matches)
            params["application_ids"] = list(dict.fromkeys(selected))
        elif params.get("count"):
            if not re.search(r"\b(?:latest|last|most recent|newest)\b", instruction, re.IGNORECASE):
                raise ValidationError("Name the applicants or explicitly ask for a number of the latest applicants.")
        elif action == AIAction.Kind.REJECT_APPLICANTS and not re.search(
                r"\b(?:all|remaining|everyone|rest)\b", instruction, re.IGNORECASE):
            raise ValidationError("Specify who to reject, or ask to reject all remaining applicants.")
    return actions.propose(company_user, action, instruction, params, as_text(data.get("explanation"), 400))
