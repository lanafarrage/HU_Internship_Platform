"""Read-only coordinator answers grounded in the portal's queries."""
import re

from django.conf import settings

from accounts.models import Roles
from accounts.permissions import require_role
from coordinator import selectors
from internships.models import InternshipApplication

from .llm import complete_json
from .services import AssistantError

LIMIT = 15
PLACEMENT_STATUSES = {"pending": "Pending", "approved": "Approved",
                      "rejected": "Rejected", "completed": "Completed"}
INTENT_PROMPT = """Classify a university coordinator's question for a read-only database lookup.
Return {"kind":"student"|"students"|"placements"|"other","query":"","status":"","count_only":false}.
Use student for questions about one named student's internship, placement status, applications,
or whether their company evaluation is in. query is the student's name or university ID only.
Use students for groups of students; status can be has_placement, no_placement, awaiting,
placed, completed, rejected, applied, none, or blank.
Use placements for lists or counts; status can be pending, approved, rejected, completed,
missing_evaluation, ready_to_complete, or blank. query can be a student, company or internship title.
Use other for how-to, private contact details, files, passwords, or requests to make changes.
Return an intent only. Never answer the question itself."""


def _direct_question(question):
    text = question.strip().rstrip("?.!")
    for pattern in (
        r"(?:what is|what are|what['\u2019]s|show me|tell me about|check) (?P<name>.+?)['\u2019]s (?:current )?(?:placement(?: status)?|internship|applications|evaluation)",
        r"(?:where is|where has) (?P<name>.+?) (?:placed|interning|been placed)",
        r"(?:show me|tell me about|check|what is|what is the status of) (?:the )?(?:placement(?: status)?|internship|applications|evaluation) (?:for|of) (?P<name>.+)",
        r"(?:show me|tell me about|look up) student (?P<name>[\w -]{2,80})",
        r"does (?P<name>.+?) have (?:an? )?(?:approved )?(?:internship|placement)",
    ):
        match = re.fullmatch(pattern, text, re.IGNORECASE)
        if match and not re.search(r"\b(?:students|placements|evaluations|applications|internships)\b",
                                   match["name"], re.IGNORECASE):
            return {"kind": "student", "query": match["name"]}
    patterns = (
        (r"(?:which|list|show(?: me)?|how many) students (?:have no (?:approved )?placements?|are unplaced|still need a placement)", "students", "no_placement"),
        (r"(?:which|list|show(?: me)?|how many) students (?:have (?:an? )?(?:approved )?placements?|are placed)", "students", "has_placement"),
        (r"(?:which|list|show(?: me)?|how many) (?:placements|students) (?:are )?(?:waiting for|awaiting|pending) approval", "placements", "pending"),
        (r"(?:list|show(?: me)?|how many|which) (?:all )?(?:(approved|completed|rejected|pending) )?placements", "placements", ""),
        (r"(?:which|how many) placements (?:are |have been )(approved|completed|rejected|pending)", "placements", ""),
        (r"(?:which|list|show(?: me)?|how many) placements (?:are )?ready to complete", "placements", "ready_to_complete"),
        (r"(?:which|list|show(?: me)?|how many) placements (?:are )?(?:missing|waiting for) (?:an? )?evaluations?", "placements", "missing_evaluation"),
        (r"(?:list|show(?: me)?|how many) (?:all )?students(?: and their placements)?", "students", ""),
    )
    for pattern, kind, status in patterns:
        match = re.fullmatch(pattern, text, re.IGNORECASE)
        if match:
            return {"kind": kind, "status": status or (match[1].lower() if match.lastindex and match[1] else ""),
                    "count_only": text.lower().startswith("how many")}
    return None


def _listing_label(application):
    listing = application.listing
    return f"{listing.title} at {listing.company.company_name or listing.company.username}"


def _placement_summary(application):
    label = application.get_placement_status_display()
    if application.placement_status == selectors.PENDING:
        label = "Awaiting coordinator approval"
    if application.placement_status in selectors.PLACED:
        evaluation = "evaluation received" if application.evaluation_or_none else "evaluation pending"
        label += f" ({evaluation})"
    if application.placement_status == selectors.COMPLETED and application.final_result:
        label += f", {application.get_final_result_display()}"
    return f"{_listing_label(application)} - {label}"


def _student_answer(query):
    matches = selectors.filter_students(selectors.students_with_status(), query=query).order_by("pk")
    exact = matches.filter(username__iexact=query).first()
    students = [exact] if exact else list(matches[:2])
    if not students:
        return f'I found no active student matching "{query}". Try their full name or university ID.'
    if len(students) > 1:
        return "More than one student matches. Please give the student's full name or university ID."
    student = students[0]
    status = selectors.STUDENT_STATUS_LABELS[student.placement_state]
    placements = selectors.placements().filter(student__user=student).order_by("-applied_at", "-pk")
    lines = [f"{student.display_name} - {status}."]
    rows = list(placements[:LIMIT])
    if rows:
        lines.extend(f"- {_placement_summary(row)}" for row in rows)
    else:
        applications = (InternshipApplication.objects.filter(student__user=student)
                        .select_related("listing", "listing__company").order_by("-applied_at", "-pk"))
        lines.append("No placement on record.")
        lines.extend(f"- {_listing_label(row)} ? application {row.get_status_display()}"
                     for row in applications[:LIMIT])
    return "\n".join(lines)


def _group_answer(intent, query):
    status = intent.get("status", "")
    if intent["kind"] == "students":
        if status not in {"", *selectors.STUDENT_STATUS_LABELS, *selectors.STUDENT_GROUPS}:
            return None
        results = selectors.filter_students(selectors.students_with_status(), status, query).order_by(
            "first_name", "last_name", "pk")
        label = selectors.STUDENT_STATUS_LABELS.get(status)
        if status in selectors.STUDENT_GROUPS:
            label = selectors.STUDENT_GROUPS[status][0]
        heading = f"Students ({label})" if label else "Students"
        describe = lambda row: f"{row.display_name} - {selectors.STUDENT_STATUS_LABELS[row.placement_state]}"
    else:
        results = selectors.placements()
        if status in PLACEMENT_STATUSES:
            results = results.filter(placement_status=PLACEMENT_STATUSES[status])
        elif status == "missing_evaluation":
            results = selectors.approved_without_evaluation()
        elif status == "ready_to_complete":
            results = selectors.ready_to_complete()
        elif status:
            return None
        results = results.order_by("-applied_at", "-pk")
        heading = {
            "pending": "Placements awaiting approval", "approved": "Approved placements",
            "rejected": "Rejected placements", "completed": "Completed placements",
            "missing_evaluation": "Placements missing an evaluation",
            "ready_to_complete": "Placements ready to complete",
        }.get(status, "Placements")
        if query:
            results = selectors.search_placements(results, query) | results.filter(listing__title__icontains=query)
        describe = lambda row: f"{row.student.user.display_name}: {_placement_summary(row)}"

    total = results.count()
    lines = [f"{heading}: {total}."]
    if intent.get("count_only") is not True:
        rows = list(results[:LIMIT])
        by_student = {}
        if intent["kind"] == "students" and rows:
            placements = selectors.placements().filter(
                student__user_id__in=[row.pk for row in rows]).order_by("-applied_at", "-pk")
            for placement in placements:
                by_student.setdefault(placement.student.user_id, _placement_summary(placement))
        for row in rows:
            detail = by_student.get(row.pk)
            lines.append(f"- {describe(row)}" + (f" | {detail}" if detail else ""))
        if total > LIMIT:
            lines.append(f"Showing {LIMIT}. Use the {intent['kind'].title()} page for the full list.")
    return "\n".join(lines)


def answer_coordinator(user, question):
    require_role(user, Roles.COORDINATOR)
    intent = _direct_question(question)
    if intent is None:
        if not settings.AI_API_KEY or not re.search(
                r"\b(?:students?|placements?|applications?|approved|approval|interning|evaluations?|placed)\b",
                question, re.IGNORECASE):
            return None
        try:
            intent = complete_json(INTENT_PROMPT, {"question": question}, max_tokens=600)
        except AssistantError:
            return ("I can look up a student's placement or list placements by status. "
                    "Try 'What is Sara Ali's placement status?' or 'Which placements are awaiting approval?'")
    kind = intent.get("kind")
    query = intent.get("query", "")
    if not isinstance(query, str):
        return None
    query = query.strip()[:120]
    if kind == "student" and query:
        return _student_answer(query)
    if kind in ("students", "placements") and isinstance(intent.get("status", ""), str):
        return _group_answer(intent, query)
    return None
