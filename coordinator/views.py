"""The coordinator's pages: approval queue, placements, students, evaluations, profile.

Every page is coordinator-only (@role_required). Student data is read-only here:
the only changes a coordinator can make are placement decisions and completion,
and those go through `services`, which re-check the rules.
"""
import mimetypes
import os

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.models import Roles, User
from accounts.permissions import role_required
from internships.models import InternshipApplication
from internships.services import skill_alignment, with_alignment
from profiles.models import StudentProfile

from . import selectors, services
from .forms import ApproveForm, CompleteForm, CoordinatorProfileForm, RejectForm

App = InternshipApplication
coordinator_only = role_required(Roles.COORDINATOR)


def _error_text(error):
    return " ".join(error.messages) if isinstance(error, ValidationError) else str(error)


def _back(request, fallback, *args):
    """Return to the page the form was on (same site only), else to `fallback`."""
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect(fallback, *args)


def _who(application):
    company = application.listing.company
    return (f"{application.student.full_name} at "
            f"{company.company_name or company.username} ({application.listing.title})")


# ---------------- Approval queue ----------------

@coordinator_only
def queue(request):
    rows = with_alignment(selectors.pending_placements())
    elsewhere = selectors.placed_elsewhere(rows)
    for application in rows:
        application.placed_elsewhere = elsewhere[application.pk]
    return render(request, "coordinator/queue.html", {"rows": rows})


# ---------------- All placements ----------------

@coordinator_only
def placement_list(request):
    placements = selectors.placements()
    status = request.GET.get("status", "")
    if status in dict(App.PLACEMENT_STATUS_CHOICES):
        placements = placements.filter(placement_status=status)
    evaluation = request.GET.get("evaluation", "")
    if evaluation == "missing":
        placements = placements.filter(evaluation__isnull=True)
    elif evaluation == "received":
        placements = placements.filter(evaluation__isnull=False)
    query = request.GET.get("q", "").strip()[:100]
    placements = selectors.search_placements(placements, query).order_by("-status_updated_at", "-applied_at")
    return render(request, "coordinator/placement_list.html", {
        "placements": placements,
        "status": status,
        "evaluation": evaluation,
        "query": query,
        "statuses": App.PLACEMENT_STATUS_CHOICES,
    })


def _history(application, evaluation):
    """What happened to this placement, in order: [(when, text, note), ...]."""
    company = application.listing.company
    history = [(application.applied_at, "Student applied", "")]
    if application.status_updated_at:
        history.append((application.status_updated_at,
                        f"Accepted by {company.company_name or company.username}", ""))
    if application.placement_decided_at:
        decision = "Approved" if application.placement_status != App.PLACEMENT_REJECTED else "Rejected"
        history.append((application.placement_decided_at, f"{decision} by the coordinator",
                        application.placement_note))
    if evaluation:
        history.append((evaluation.submitted_at, "Company submitted its evaluation", ""))
    if application.placement_status == App.PLACEMENT_COMPLETED:
        history.append((None, f"Completed by the coordinator: {application.get_final_result_display()}",
                        application.final_comment))
    return history


@coordinator_only
def placement_detail(request, pk):
    application = get_object_or_404(selectors.placements(), pk=pk)
    application.alignment = skill_alignment(application.student, application.listing)
    application.placed_elsewhere = selectors.placed_elsewhere([application])[application.pk]
    evaluation = application.evaluation_or_none
    profile = application.student
    return render(request, "coordinator/placement_detail.html", {
        "a": application,
        "profile": profile,
        "skills": profile.student_skills.all(),
        "evaluation": evaluation,
        "history": _history(application, evaluation),
        "can_decide": application.placement_status == App.PLACEMENT_PENDING,
        "can_complete": application.placement_status == App.PLACEMENT_APPROVED and evaluation is not None,
        "complete_form": CompleteForm(),
    })


@coordinator_only
@require_POST
def approve(request, pk):
    get_object_or_404(selectors.placements(), pk=pk)
    form = ApproveForm(request.POST)
    if not form.is_valid():
        messages.error(request, "The note is too long.")
        return _back(request, "coordinator:placement_detail", pk)
    try:
        application = services.approve_placement(request.user, pk, form.cleaned_data["note"])
    except ValidationError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, f"Placement approved: {_who(application)}.")
    return _back(request, "coordinator:placement_detail", pk)


@coordinator_only
@require_POST
def reject(request, pk):
    get_object_or_404(selectors.placements(), pk=pk)
    form = RejectForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Not rejected: give a reason for rejecting this placement.")
        return _back(request, "coordinator:placement_detail", pk)
    try:
        application = services.reject_placement(request.user, pk, form.cleaned_data["reason"])
    except ValidationError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, f"Placement rejected: {_who(application)}. The student can see your reason.")
    return _back(request, "coordinator:placement_detail", pk)


@coordinator_only
@require_POST
def complete(request, pk):
    get_object_or_404(selectors.placements(), pk=pk)
    form = CompleteForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose Pass or Fail.")
        return _back(request, "coordinator:placement_detail", pk)
    try:
        application = services.complete_placement(
            request.user, pk, form.cleaned_data["result"], form.cleaned_data["comment"])
    except ValidationError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(
            request, f"Placement completed ({application.final_result}): {_who(application)}.")
    return _back(request, "coordinator:placement_detail", pk)


# ---------------- Students (read-only) ----------------

@coordinator_only
def student_list(request):
    status = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()[:100]
    students = selectors.filter_students(selectors.students_with_status(), status, query)
    students = list(students.order_by("first_name", "last_name", "username"))
    for student in students:
        student.status_label = selectors.STUDENT_STATUS_LABELS[student.placement_state]
    return render(request, "coordinator/student_list.html", {
        "students": students,
        "status": status,
        "query": query,
        "statuses": selectors.STUDENT_STATUSES,
        "groups": [(key, label) for key, (label, _states) in selectors.STUDENT_GROUPS.items()],
    })


@coordinator_only
def student_detail(request, pk):
    student = get_object_or_404(selectors.students_with_status(), pk=pk)
    profile = StudentProfile.objects.filter(user=student).first()
    applications = list(
        App.objects.filter(student__user=student)
        .select_related("listing", "listing__company", "evaluation")
        .order_by("-applied_at"))
    return render(request, "coordinator/student_detail.html", {
        "student": student,
        "status_label": selectors.STUDENT_STATUS_LABELS[student.placement_state],
        "profile": profile,
        "skills": profile.student_skills.select_related("skill").order_by("skill__name") if profile else [],
        "applications": applications,
        "placements": [a for a in applications if a.is_placement],
        "evaluated": [a for a in applications if a.is_placement and a.evaluation_or_none],
    })


@coordinator_only
def student_cv(request, pk):
    """The CV on a student's profile (applications keep their own copy)."""
    profile = get_object_or_404(StudentProfile, user__pk=pk, user__role=Roles.STUDENT)
    if not profile.cv:
        raise Http404("This student has no CV on their profile.")
    try:
        handle = profile.cv.open("rb")
    except FileNotFoundError:
        raise Http404("The CV file is missing.")
    extension = os.path.splitext(profile.cv.name)[1].lower()
    content_type = mimetypes.guess_type(profile.cv.name)[0] or "application/octet-stream"
    return FileResponse(handle, as_attachment=extension != ".pdf",
                        filename=f"CV - {profile.full_name}{extension}", content_type=content_type)


# ---------------- Evaluations ----------------

@coordinator_only
def evaluation_list(request):
    evaluations = selectors.evaluations()
    status = request.GET.get("status", "")
    if status in (App.PLACEMENT_APPROVED, App.PLACEMENT_COMPLETED):
        evaluations = evaluations.filter(application__placement_status=status)
    return render(request, "coordinator/evaluation_list.html", {
        "evaluations": evaluations.order_by("-submitted_at"),
        "status": status,
    })


@coordinator_only
def evaluation_detail(request, pk):
    evaluation = get_object_or_404(selectors.evaluations(), pk=pk)
    application = evaluation.application
    return render(request, "coordinator/evaluation_detail.html", {
        "evaluation": evaluation,
        "a": application,
        "can_complete": application.placement_status == App.PLACEMENT_APPROVED,
        "complete_form": CompleteForm(),
    })


# ---------------- Profile ----------------

@coordinator_only
def profile(request):
    # A separate copy, so a rejected edit doesn't change the name shown in the header
    account = User.objects.get(pk=request.user.pk)
    form = CoordinatorProfileForm(request.POST or None, instance=account)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile saved.")
        return redirect("coordinator:profile")
    return render(request, "coordinator/profile.html", {"form": form, "account": request.user})
