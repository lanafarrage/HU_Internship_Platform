"""Presentation layer for placements, progress reports and evaluations.

Views stay thin: they fetch records through `selectors` (already scoped to the
user, so other people's records 404) and hand changes to `services`, which
enforce the role and ownership rules.
"""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Roles
from accounts.permissions import role_required
from documents.models import Placement

from internships.models import InternshipApplication

from . import services
from .forms import (
    EvaluationForm, InternEvaluationReportForm, PlacementDecisionForm, ProgressReportForm,
    ReportFeedbackForm, SupervisorAssignmentForm)
from .models import Evaluation, InternEvaluationReport, ProgressReport
from .selectors import (
    evaluations_visible_to, intern_reports_visible_to, placements_visible_to, reports_visible_to)

ALL_ROLES = (Roles.STUDENT, Roles.COMPANY_REP, Roles.COORDINATOR, Roles.SUPERVISOR)


def _error_text(error):
    return " ".join(error.messages) if isinstance(error, ValidationError) else str(error)


# ---------------- Placements ----------------

@role_required(*ALL_ROLES)
def placement_list(request):
    placements = placements_visible_to(request.user)
    status = request.GET.get("status", "")
    if status in Placement.Status.values:
        placements = placements.filter(status=status)
    return render(request, "placements/placement_list.html", {
        "placements": placements,
        "status": status,
        "statuses": Placement.Status.choices,
    })


@role_required(*ALL_ROLES)
def placement_detail(request, pk):
    placement = get_object_or_404(placements_visible_to(request.user), pk=pk)
    user = request.user
    is_coordinator = user.has_role(Roles.COORDINATOR)
    can_see_reports = user.role != Roles.COMPANY_REP or user.is_superuser
    return render(request, "placements/placement_detail.html", {
        "placement": placement,
        "is_coordinator": is_coordinator,
        "decision_form": PlacementDecisionForm() if is_coordinator else None,
        "assign_form": SupervisorAssignmentForm(
            initial={"supervisor": placement.faculty_supervisor_id}) if is_coordinator else None,
        "reports": reports_visible_to(user).filter(placement=placement) if can_see_reports else None,
        "evaluations": evaluations_visible_to(user).filter(placement=placement),
        "intern_reports": intern_reports_visible_to(user).filter(
            application_id=placement.application_id) if placement.application_id else [],
        "can_report": user.role == Roles.STUDENT and placement.is_active,
        "can_evaluate": (services.evaluator_type_for(user, placement) is not None
                         and placement.status in (Placement.Status.APPROVED, Placement.Status.COMPLETED)),
    })


@role_required(Roles.COORDINATOR)
@require_POST
def placement_decide(request, pk):
    form = PlacementDecisionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose Approve or Reject.")
        return redirect("placements:detail", pk=pk)
    try:
        placement = services.decide_placement(
            request.user, pk, form.cleaned_data["decision"], form.cleaned_data["note"])
    except ValidationError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, f"Placement {placement.get_status_display().lower()}.")
    return redirect("placements:detail", pk=pk)


@role_required(Roles.COORDINATOR)
@require_POST
def placement_assign_supervisor(request, pk):
    form = SupervisorAssignmentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a faculty supervisor.")
        return redirect("placements:detail", pk=pk)
    try:
        placement = services.assign_supervisor(request.user, pk, form.cleaned_data["supervisor"].pk)
    except ValidationError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(
            request, f"{placement.faculty_supervisor.display_name} now supervises this placement.")
    return redirect("placements:detail", pk=pk)


@role_required(Roles.COORDINATOR)
@require_POST
def placement_complete(request, pk):
    try:
        services.complete_placement(request.user, pk)
    except ValidationError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, "Placement marked as completed.")
    return redirect("placements:detail", pk=pk)


# ---------------- Progress reports ----------------

@role_required(Roles.STUDENT, Roles.SUPERVISOR, Roles.COORDINATOR)
def report_list(request):
    reports = reports_visible_to(request.user)
    status = request.GET.get("status", "")
    if status in ProgressReport.Status.values:
        reports = reports.filter(status=status)
    active = None
    if request.user.role == Roles.STUDENT:
        active = placements_visible_to(request.user).filter(status=Placement.Status.APPROVED)
    return render(request, "placements/report_list.html", {
        "reports": reports,
        "status": status,
        "statuses": ProgressReport.Status.choices,
        "active_placements": active,
    })


@role_required(Roles.STUDENT)
def report_create(request, placement_pk):
    placement = get_object_or_404(placements_visible_to(request.user), pk=placement_pk)
    if not placement.is_active:
        messages.error(request, "Progress reports can only be submitted for an active (approved) placement.")
        return redirect("placements:detail", pk=placement.pk)

    form = ProgressReportForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            report = services.submit_progress_report(request.user, placement.pk, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request, "Report submitted. Your faculty supervisor will review it and you'll see their feedback here.")
            return redirect("placements:report_detail", pk=report.pk)
    return render(request, "placements/report_form.html", {"form": form, "placement": placement})


@role_required(Roles.STUDENT, Roles.SUPERVISOR, Roles.COORDINATOR)
def report_detail(request, pk):
    report = get_object_or_404(reports_visible_to(request.user), pk=pk)
    can_review = (request.user.role == Roles.SUPERVISOR
                  and report.placement.faculty_supervisor_id == request.user.pk)
    form = None
    if can_review:
        form = ReportFeedbackForm(initial={
            "feedback": report.feedback,
            "status": report.status if report.status != ProgressReport.Status.SUBMITTED
            else ProgressReport.Status.REVIEWED,
        })
    return render(request, "placements/report_detail.html", {
        "report": report, "feedback_form": form})


@role_required(Roles.SUPERVISOR)
@require_POST
def report_feedback(request, pk):
    form = ReportFeedbackForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Write some feedback and choose a status.")
        return redirect("placements:report_detail", pk=pk)
    try:
        services.give_report_feedback(
            request.user, pk, form.cleaned_data["feedback"], form.cleaned_data["status"])
    except ValidationError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, "Feedback saved. The student can see it now.")
    return redirect("placements:report_detail", pk=pk)


# ---------------- Evaluations ----------------

@role_required(*ALL_ROLES)
def evaluation_list(request):
    to_evaluate = None
    if request.user.role == Roles.COMPANY_REP:
        # Accepted applicants who don't have an evaluation form yet
        to_evaluate = (
            InternshipApplication.objects
            .filter(listing__company=request.user, status="Accepted", evaluation_report__isnull=True)
            .select_related("listing", "student", "student__user")
            .order_by("-status_updated_at")
        )
    return render(request, "placements/evaluation_list.html", {
        "evaluations": evaluations_visible_to(request.user),
        "intern_reports": intern_reports_visible_to(request.user),
        "to_evaluate": to_evaluate,
    })


@role_required(Roles.SUPERVISOR, Roles.COMPANY_REP)
def evaluation_create(request, placement_pk):
    placement = get_object_or_404(placements_visible_to(request.user), pk=placement_pk)
    if request.user.role == Roles.COMPANY_REP and placement.application_id:
        # Companies use the university's "Evaluation of Intern" form.
        return redirect("placements:intern_report_create", application_pk=placement.application_id)
    evaluator_type = services.evaluator_type_for(request.user, placement)
    if evaluator_type is None:
        messages.error(request, "Only the intern's company supervisor or faculty supervisor can evaluate them.")
        return redirect("placements:detail", pk=placement.pk)

    form = EvaluationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            evaluation = services.submit_evaluation(request.user, placement.pk, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Evaluation submitted. The student and the coordinator can now see it.")
            return redirect("placements:evaluation_detail", pk=evaluation.pk)
    return render(request, "placements/evaluation_form.html", {
        "form": form,
        "placement": placement,
        "evaluator_label": dict(Evaluation.EvaluatorType.choices)[evaluator_type],
    })


@role_required(*ALL_ROLES)
def evaluation_detail(request, pk):
    evaluation = get_object_or_404(evaluations_visible_to(request.user), pk=pk)
    return render(request, "placements/evaluation_detail.html", {"evaluation": evaluation})


# ---------------- HU "Evaluation of Intern" form (company) ----------------

@role_required(Roles.COMPANY_REP)
def intern_report_create(request, application_pk):
    application = get_object_or_404(
        InternshipApplication.objects.select_related("listing", "student", "student__user"),
        pk=application_pk, listing__company=request.user)
    existing = InternEvaluationReport.objects.filter(application=application).first()
    if existing:
        messages.info(request, "You already submitted the evaluation form for this intern.")
        return redirect("placements:intern_report_detail", pk=existing.pk)
    if application.status != "Accepted":
        messages.error(request, "The evaluation form is for accepted applicants (your interns).")
        return redirect("company_applications")

    form = InternEvaluationReportForm(
        request.POST or None, initial=services.intern_report_initial(request.user, application))
    if request.method == "POST" and form.is_valid():
        try:
            report = services.submit_intern_report(request.user, application.pk, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request, "Evaluation submitted. The student, the coordinator and the faculty supervisor can now read it.")
            return redirect("placements:intern_report_detail", pk=report.pk)
    return render(request, "placements/intern_report_form.html", {
        "form": form, "application": application})


@role_required(*ALL_ROLES)
def intern_report_detail(request, pk):
    report = get_object_or_404(intern_reports_visible_to(request.user), pk=pk)
    return render(request, "placements/intern_report_detail.html", {
        "report": report,
        "frequencies": InternEvaluationReport.Frequency.choices,
    })
