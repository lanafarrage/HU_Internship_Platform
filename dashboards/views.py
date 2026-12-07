from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import Roles
from accounts.permissions import role_required
from documents.models import Placement
from internships.models import InternshipApplication
from internships.services import applications_for_company, applications_for_student
from placements.models import ProgressReport
from placements.selectors import (
    evaluations_visible_to, placement_counts, placements_visible_to, reports_visible_to)

from internships.services import with_alignment
from profiles.models import CompanyProfile

from .forms import CompanyProfileForm, InternshipForm
from .models import Internship


@role_required(Roles.STUDENT)
def student_dashboard(request):
    placements = placements_visible_to(request.user)
    applications = applications_for_student(request.user)
    return render(request, "dashboards/student.html", {
        "placements": placements[:3],
        "active_placement": placements.filter(status=Placement.Status.APPROVED).first(),
        "application_counts": {
            s: applications.filter(status=s).count() for s in ("Pending", "Interview", "Accepted", "Rejected")},
        "recent_reports": reports_visible_to(request.user)[:3],
    })


@role_required(Roles.COMPANY_REP)
def company_dashboard(request):
    internships = Internship.objects.filter(company=request.user).annotate(
        applicant_total=Count("applications", filter=~Q(applications__status="Withdrawn")),
        pending_total=Count("applications", filter=Q(applications__status="Pending")),
    )
    applications = applications_for_company(request.user).exclude(status="Withdrawn")
    return render(request, "dashboards/company-view.html", {
        "internships": internships,
        "open_count": internships.filter(is_open=True).count(),
        "closed_count": internships.filter(is_open=False).count(),
        "recent_applications": with_alignment(applications.order_by("-applied_at")[:6]),
        "pending_count": applications.filter(status="Pending").count(),
        "interview_count": applications.filter(status="Interview").count(),
        "status_choices": InternshipApplication.COMPANY_STATUSES,
        "interns": placements_visible_to(request.user).filter(
            status__in=[Placement.Status.APPROVED, Placement.Status.COMPLETED])[:6],
        "accepted_applications": applications.filter(status="Accepted").select_related(
            "evaluation_report").order_by("-status_updated_at")[:6],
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
def internship_edit(request, pk):
    internship = get_object_or_404(Internship, pk=pk, company=request.user)
    form = InternshipForm(request.POST or None, instance=internship)
    if form.is_valid():
        form.save()
        messages.success(request, "Listing updated.")
        return redirect("dashboards:company")
    return render(request, "dashboards/internship_form.html",
                  {"form": form, "page_title": "Edit internship listing"})


@role_required(Roles.COMPANY_REP)
@require_POST
def internship_close(request, pk):
    internship = get_object_or_404(Internship, pk=pk, company=request.user)
    internship.is_open = False
    internship.save()
    messages.success(request, "Listing closed.")
    return redirect("dashboards:company")


@role_required(Roles.COMPANY_REP)
def internship_delete(request, pk):
    internship = get_object_or_404(Internship, pk=pk, company=request.user)
    if request.method == "POST":
        internship.delete()
        messages.success(request, "Listing deleted.")
        return redirect("dashboards:company")
    return render(request, "dashboards/internship_confirm_delete.html",
                  {"internship": internship})


@role_required(Roles.COORDINATOR)
def coordinator_dashboard(request):
    placements = placements_visible_to(request.user)
    return render(request, "dashboards/coordinator.html", {
        "counts": placement_counts(),
        "proposed": placements.filter(status=Placement.Status.PROPOSED).order_by("created_at")[:8],
        "unassigned": placements.filter(
            status=Placement.Status.APPROVED, faculty_supervisor__isnull=True)[:8],
        "recent_decisions": placements.exclude(decided_at=None).order_by("-decided_at")[:5],
        "reports_waiting": reports_visible_to(request.user).filter(
            status=ProgressReport.Status.SUBMITTED).count(),
    })


@role_required(Roles.SUPERVISOR)
def supervisor_dashboard(request):
    placements = placements_visible_to(request.user)
    reports = reports_visible_to(request.user)
    return render(request, "dashboards/supervisor.html", {
        "students": placements.filter(
            status__in=[Placement.Status.APPROVED, Placement.Status.COMPLETED]),
        "reports_waiting": reports.filter(status=ProgressReport.Status.SUBMITTED),
        "recent_reports": reports.exclude(status=ProgressReport.Status.SUBMITTED)[:5],
        "evaluations": evaluations_visible_to(request.user).filter(evaluator=request.user)[:5],
    })