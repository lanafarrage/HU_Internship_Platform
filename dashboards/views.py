from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Roles
from accounts.permissions import role_required
from coordinator import selectors as coordinator_selectors
from internships.models import InternshipApplication
from internships.services import (
    PROTECTED_LISTING_MESSAGE,
    applications_for_company,
    applications_for_student,
    deletable_internships,
    delete_internship,
    with_alignment,
)
from profiles.models import CompanyProfile

from .forms import CompanyProfileForm, InternshipForm
from .models import Internship

App = InternshipApplication


@role_required(Roles.STUDENT)
def student_dashboard(request):
    applications = applications_for_student(request.user)
    # The placement to show: an approved one first, then completed, awaiting, rejected
    placement = (
        applications_for_student(request.user, include_archived=True)
        .filter(status="Accepted")
        .annotate(rank=Case(
            When(placement_status=App.PLACEMENT_APPROVED, then=Value(0)),
            When(placement_status=App.PLACEMENT_COMPLETED, then=Value(1)),
            When(placement_status=App.PLACEMENT_PENDING, then=Value(2)),
            default=Value(3), output_field=IntegerField()))
        .order_by("rank", "-status_updated_at")
        .first()
    )
    return render(request, "dashboards/student.html", {
        "placement": placement,
        "application_counts": {
            s: applications.filter(status=s).count() for s in ("Pending", "Interview", "Accepted", "Rejected")},
    })


@role_required(Roles.COMPANY_REP)
def company_dashboard(request):
    internships = Internship.objects.filter(company=request.user, removed_at__isnull=True).annotate(
        applicant_total=Count("applications", filter=~Q(applications__status__in=["Withdrawn", "Removed"])),
        pending_total=Count("applications", filter=Q(applications__status="Pending")),
    )
    applications = applications_for_company(request.user).exclude(status="Withdrawn")
    accepted = applications.filter(status="Accepted").select_related("evaluation")
    return render(request, "dashboards/company-view.html", {
        "internships": internships,
        "open_count": internships.filter(is_open=True).count(),
        "closed_count": internships.filter(is_open=False).count(),
        "recent_applications": with_alignment(applications.order_by("-applied_at")[:6]),
        "pending_count": applications.filter(status="Pending").count(),
        "interview_count": applications.filter(status="Interview").count(),
        "status_choices": InternshipApplication.COMPANY_STATUSES,
        "interns": accepted.filter(
            placement_status__in=[App.PLACEMENT_APPROVED, App.PLACEMENT_COMPLETED],
        ).order_by("-placement_decided_at")[:6],
        "awaiting_coordinator": accepted.filter(
            placement_status__in=[App.PLACEMENT_PENDING, App.PLACEMENT_REJECTED],
        ).order_by("-status_updated_at")[:6],
        "company_profile": CompanyProfile.objects.filter(user=request.user).first(),
    })


@role_required(Roles.COMPANY_REP)
def company_profile_edit(request):
    """Company Profile & Overview: name, email, location, working hours, overview."""
    profile = CompanyProfile.for_user(request.user)
    form = CompanyProfileForm(request.POST or None, instance=profile, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Company profile saved. Students see it on your internship listings.")
        return redirect("dashboards:company")
    return render(request, "dashboards/company_profile_form.html", {"form": form})


@role_required(Roles.COMPANY_REP)
def internship_create(request):
    form = InternshipForm(request.POST or None)
    if form.is_valid():
        internship = form.save(commit=False)
        internship.company = request.user  # set by the server
        internship.save()
        messages.success(request, "Listing created.")
        return redirect("dashboards:company")
    return render(request, "dashboards/internship_form.html",
                  {"form": form, "page_title": "Create internship listing"})


@role_required(Roles.COMPANY_REP)
def internship_edit(request, public_id):
    internship = get_object_or_404(Internship, public_id=public_id, company=request.user, removed_at__isnull=True)
    form = InternshipForm(request.POST or None, instance=internship)
    if form.is_valid():
        form.save()
        messages.success(request, "Listing updated.")
        return redirect("dashboards:company")
    return render(request, "dashboards/internship_form.html",
                  {"form": form, "page_title": "Edit internship listing"})


@role_required(Roles.COMPANY_REP)
@require_POST
def internship_close(request, public_id):
    internship = get_object_or_404(Internship, public_id=public_id, company=request.user, removed_at__isnull=True)
    internship.is_open = False
    internship.save(update_fields=["is_open", "updated_at"])
    messages.success(request, "Listing closed.")
    return redirect("dashboards:company")


@role_required(Roles.COMPANY_REP)
@require_POST
def internship_reopen(request, public_id):
    internship = get_object_or_404(Internship, public_id=public_id, company=request.user, removed_at__isnull=True)
    now = timezone.now()
    if Internship.objects.filter(pk=internship.pk, company=request.user, removed_at__isnull=True, deadline__gte=timezone.localdate(now)).update(
        is_open=True, updated_at=now,
    ):
        messages.success(request, "Listing reopened.")
    else:
        messages.error(request, "Set a new application deadline before reopening this listing.")
    return redirect("dashboards:company")


@role_required(Roles.COMPANY_REP)
def internship_delete(request, public_id):
    internship = get_object_or_404(Internship, public_id=public_id, company=request.user, removed_at__isnull=True)
    if request.method == "POST":
        try:
            delete_internship(request.user, internship.pk)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, "Listing deleted.")
        return redirect("dashboards:company")
    return render(request, "dashboards/internship_confirm_delete.html", {
        "internship": internship,
        "delete_blocked": not deletable_internships(request.user).filter(pk=internship.pk).exists(),
        "protected_message": PROTECTED_LISTING_MESSAGE,
    })


@role_required(Roles.COORDINATOR)
def coordinator_dashboard(request):
    return render(request, "dashboards/coordinator.html", {
        "counts": coordinator_selectors.dashboard_counts(),
        "pending": coordinator_selectors.pending_placements()[:6],
        "missing_evaluation": coordinator_selectors.approved_without_evaluation()[:6],
        "ready": coordinator_selectors.ready_to_complete()[:6],
    })


@role_required(Roles.SUPERVISOR)
def supervisor_dashboard(request):
    """The faculty supervisor role is no longer used: its duties belong to the coordinator."""
    return render(request, "dashboards/supervisor.html")



@role_required(Roles.SUPERVISOR)
def supervisor_profile(request):
    return render(request, "dashboards/supervisor_profile.html")
