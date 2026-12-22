"""Presentation layer for the AI features. All logic lives in company_ai,
student_ai and actions; these views only handle HTTP, rate limits and messages."""
from uuid import UUID

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import Roles
from accounts.permissions import role_required
from dashboards.models import Internship
from internships.views import apply_page_context, get_student_profile

from . import actions, company_ai, student_ai, undo_actions
from .models import AIAction
from .services import AssistantError
from .views import _is_rate_limited

RATE_LIMIT_MESSAGE = "You're using the AI too fast. Please wait a minute and try again."


def _error_text(error):
    if isinstance(error, AssistantError):
        return error.message
    if isinstance(error, ValidationError):
        return " ".join(error.messages)
    return str(error)


# ---------------- Company ----------------

@role_required(Roles.COMPANY_REP)
def rank_applicants(request, public_id):
    # GET shows the plain skill-match order; the AI only runs when the user asks (POST).
    use_ai = request.method == "POST"
    if use_ai and _is_rate_limited(request.user.id):
        messages.error(request, RATE_LIMIT_MESSAGE)
        use_ai = False
    result = company_ai.rank_applicants(request.user, public_id, use_ai=use_ai)
    return render(request, "assistant/rank.html", {**result, "ran": use_ai})


# ---------------- Natural-language actions (company + student) ----------------

EXAMPLES = {
    Roles.COMPANY_REP: [
        "The front end role is full, reject the 3 latest applicants",
        "Reject all remaining pending applicants for the Data Analyst internship",
        "Rank applicants for the Data Analyst internship by skill match",
        "Delete the Cybersecurity internship listing",
        "Accept my top 3 applicants and reject the others",
        "Delete the last 5 applicants",
        "Delete the 2 latest applications for the Data Analyst internship",
        "Reopen the Cybersecurity internship",
        "Accept the 2 latest applicants for the Data Analyst internship",
        "Archive the Cybersecurity listing, we filled it",
    ],
    Roles.STUDENT: [
        "Apply to all Data Science internships found",
        "Apply to the top 3 internships that fit me",
        "Apply to the 3 internships closest to me",
        "Withdraw from all my applications",
        "Withdraw my application to Acme",
        "Archive all my rejected applications",
    ],
}


@role_required(Roles.COMPANY_REP, Roles.STUDENT)
def action_new(request):
    instruction = ""
    error = ""
    if request.method == "POST":
        instruction = request.POST.get("instruction", "").strip()
        if _is_rate_limited(request.user.id):
            error = RATE_LIMIT_MESSAGE
        else:
            try:
                if request.user.role == Roles.COMPANY_REP:
                    action = company_ai.propose_recruitment_action(request.user, instruction)
                else:
                    action = student_ai.propose_application_action(request.user, instruction)
            except (ValidationError, AssistantError) as exc:
                error = _error_text(exc)
            else:
                if isinstance(action, dict):
                    return redirect("assistant:rank_applicants", public_id=action["rank_listing_id"])
                return redirect("assistant:action_detail", pk=action.pk)
    return render(request, "assistant/action_new.html", {
        "instruction": instruction,
        "error": error,
        "examples": EXAMPLES.get(request.user.role, []),
        "history": Paginator(AIAction.objects.filter(user=request.user), 8).get_page(request.GET.get("page")),
    })


@role_required(Roles.COMPANY_REP, Roles.STUDENT, Roles.COORDINATOR)
def action_detail(request, pk):
    action = actions.get_own_action(request.user, pk)
    rows = actions.preview_rows(action)
    return render(request, "assistant/action_detail.html", {
        "action": action,
        "rows": rows,
        "cv_name": action.params.get("cv_name", "").rsplit("/", 1)[-1],
        "expired": action.status == AIAction.Status.PROPOSED and action.is_expired,
    })


@role_required(Roles.COMPANY_REP, Roles.STUDENT, Roles.COORDINATOR)
@require_POST
def action_confirm(request, pk):
    try:
        action = actions.confirm(request.user, pk)
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
    else:
        messages.success(request, action.result)
    return redirect("assistant:action_detail", pk=pk)


@role_required(Roles.COMPANY_REP, Roles.STUDENT, Roles.COORDINATOR)
@require_POST
def action_cancel(request, pk):
    actions.cancel(request.user, pk)
    messages.info(request, "Cancelled. Nothing was changed.")
    return redirect("assistant:chat" if request.user.role == Roles.COORDINATOR else "assistant:action_new")


@role_required(Roles.COMPANY_REP, Roles.STUDENT)
@require_http_methods(["GET", "POST"])
def action_undo(request, pk):
    if request.method == "POST":
        try:
            action = undo_actions.undo(request.user, pk)
        except ValidationError as exc:
            messages.error(request, _error_text(exc))
        else:
            messages.success(request, action.undo_result)
        return redirect("assistant:action_detail", pk=pk)

    action = actions.get_own_action(request.user, pk)
    rows = undo_actions.preview(action)
    return render(request, "assistant/action_undo.html", {
        "action": action,
        "rows": rows,
        "skipped": len(action.undo_changes) - len(rows) if action.can_undo else 0,
        "submission": action.kind in undo_actions.SUBMISSIONS,
    })


# ---------------- Student ----------------

@role_required(Roles.STUDENT)
@require_POST
def student_fit(request, public_id):
    if _is_rate_limited(request.user.id):
        messages.error(request, RATE_LIMIT_MESSAGE)
        return redirect("apply_internship", public_id=public_id)
    result = student_ai.assess_fit(request.user, public_id)
    return render(request, "assistant/fit.html", result)


@role_required(Roles.STUDENT)
def student_compare(request):
    source = request.POST if request.method == "POST" else request.GET
    try:
        ids = list(dict.fromkeys(UUID(value) for value in source.getlist("ids")))
    except ValueError:
        messages.error(request, "Pick internships from Browse Internships to compare.")
        return redirect("browse_internships")
    use_ai = request.method == "POST"
    if use_ai and _is_rate_limited(request.user.id):
        messages.error(request, RATE_LIMIT_MESSAGE)
        use_ai = False
    try:
        if not 2 <= len(ids) <= student_ai.MAX_COMPARE:
            raise ValidationError(f"Pick between 2 and {student_ai.MAX_COMPARE} internships to compare.")
        by_public_id = dict(Internship.objects.filter(public_id__in=ids).values_list("public_id", "pk"))
        if len(by_public_id) != len(ids):
            raise PermissionDenied("Some of these internships aren't available.")
        result = student_ai.compare_internships(request.user, [by_public_id[identifier] for identifier in ids],
                                                use_ai=use_ai)
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
        return redirect("browse_internships")
    return render(request, "assistant/compare.html", {**result, "ids": ids})


@role_required(Roles.STUDENT)
@require_POST
def student_draft(request, public_id):
    listing = student_ai.listing_for_student(request.user, public_id)
    draft, ai_error = "", ""
    if _is_rate_limited(request.user.id):
        ai_error = RATE_LIMIT_MESSAGE
    else:
        try:
            draft = student_ai.draft_application_note(request.user, listing.pk, request.POST.get("notes", ""))
        except AssistantError as exc:
            ai_error = exc.message
    context = apply_page_context(request, listing, get_student_profile(request),
                                 draft=draft, ai_error=ai_error)
    return render(request, "internships/apply.html", context)
