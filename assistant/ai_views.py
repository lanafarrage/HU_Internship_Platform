"""Presentation layer for the AI features. All logic lives in company_ai,
student_ai and actions; these views only handle HTTP, rate limits and messages."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Roles
from accounts.permissions import role_required
from internships.views import apply_page_context, get_student_profile

from . import actions, company_ai, student_ai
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
def rank_applicants(request, pk):
    # GET shows the plain skill-match order; the AI only runs when the user asks (POST).
    use_ai = request.method == "POST"
    if use_ai and _is_rate_limited(request.user.id):
        messages.error(request, RATE_LIMIT_MESSAGE)
        use_ai = False
    result = company_ai.rank_applicants(request.user, pk, use_ai=use_ai)
    return render(request, "assistant/rank.html", {**result, "ran": use_ai})


# ---------------- Natural-language actions (company + student) ----------------

EXAMPLES = {
    Roles.COMPANY_REP: [
        "The front end role is full, reject the 3 latest applicants",
        "Reject all remaining pending applicants for the Data Analyst internship",
        "Archive the Cybersecurity listing, we filled it",
    ],
    Roles.STUDENT: [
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
                return redirect("assistant:action_detail", pk=action.pk)
    return render(request, "assistant/action_new.html", {
        "instruction": instruction,
        "error": error,
        "examples": EXAMPLES.get(request.user.role, []),
        "history": AIAction.objects.filter(user=request.user)[:8],
    })


@role_required(Roles.COMPANY_REP, Roles.STUDENT)
def action_detail(request, pk):
    action = actions.get_own_action(request.user, pk)
    rows = actions.preview_rows(action)
    return render(request, "assistant/action_detail.html", {
        "action": action,
        "rows": rows,
        "expired": action.status == AIAction.Status.PROPOSED and action.is_expired,
    })


@role_required(Roles.COMPANY_REP, Roles.STUDENT)
@require_POST
def action_confirm(request, pk):
    try:
        action = actions.confirm(request.user, pk)
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
    else:
        messages.success(request, action.result)
    return redirect("assistant:action_detail", pk=pk)


@role_required(Roles.COMPANY_REP, Roles.STUDENT)
@require_POST
def action_cancel(request, pk):
    actions.cancel(request.user, pk)
    messages.info(request, "Cancelled. Nothing was changed.")
    return redirect("assistant:action_new")


# ---------------- Student ----------------

@role_required(Roles.STUDENT)
@require_POST
def student_fit(request, pk):
    if _is_rate_limited(request.user.id):
        messages.error(request, RATE_LIMIT_MESSAGE)
        return redirect("apply_internship", pk=pk)
    result = student_ai.assess_fit(request.user, pk)
    return render(request, "assistant/fit.html", result)


@role_required(Roles.STUDENT)
def student_compare(request):
    source = request.POST if request.method == "POST" else request.GET
    ids = source.getlist("ids")
    use_ai = request.method == "POST"
    if use_ai and _is_rate_limited(request.user.id):
        messages.error(request, RATE_LIMIT_MESSAGE)
        use_ai = False
    try:
        result = student_ai.compare_internships(request.user, ids, use_ai=use_ai)
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
        return redirect("browse_internships")
    return render(request, "assistant/compare.html", {**result, "ids": ids})


@role_required(Roles.STUDENT)
@require_POST
def student_draft(request, pk):
    listing = student_ai.listing_for_student(request.user, pk)
    draft, ai_error = "", ""
    if _is_rate_limited(request.user.id):
        ai_error = RATE_LIMIT_MESSAGE
    else:
        try:
            draft = student_ai.draft_application_note(request.user, pk, request.POST.get("notes", ""))
        except AssistantError as exc:
            ai_error = exc.message
    context = apply_page_context(request, listing, get_student_profile(request),
                                 draft=draft, ai_error=ai_error)
    return render(request, "internships/apply.html", context)
