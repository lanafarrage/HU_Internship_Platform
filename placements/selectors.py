"""Data-access layer: every query here is already scoped to what the user may see.

Views fetch records through these functions (never `Model.objects.get(pk=...)`
directly), so a record that belongs to someone else simply isn't found.
"""
from django.db.models import Count, Q

from accounts.models import Roles, User
from documents.models import Placement

from .models import Evaluation, InternEvaluationReport, ProgressReport


def placements_visible_to(user):
    qs = Placement.objects.select_related(
        "student", "internship", "internship__company", "faculty_supervisor", "decided_by")
    if user.is_superuser or user.role == Roles.COORDINATOR:
        return qs
    if user.role == Roles.SUPERVISOR:
        return qs.filter(faculty_supervisor=user)
    if user.role == Roles.COMPANY_REP:
        return qs.filter(internship__company=user)
    if user.role == Roles.STUDENT:
        return qs.filter(student=user)
    return qs.none()


def reports_visible_to(user):
    """Students see their own; faculty supervisors see their assigned students';
    coordinators see all. Company representatives don't see progress reports."""
    qs = ProgressReport.objects.select_related(
        "placement", "student", "feedback_by", "placement__faculty_supervisor")
    if user.is_superuser or user.role == Roles.COORDINATOR:
        return qs
    if user.role == Roles.SUPERVISOR:
        return qs.filter(placement__faculty_supervisor=user)
    if user.role == Roles.STUDENT:
        return qs.filter(student=user)
    return qs.none()


def evaluations_visible_to(user):
    """Student: their own. Faculty supervisor: every evaluation on placements they
    supervise. Company: the evaluations they wrote. Coordinator: all."""
    qs = Evaluation.objects.select_related("placement", "student", "evaluator")
    if user.is_superuser or user.role == Roles.COORDINATOR:
        return qs
    if user.role == Roles.SUPERVISOR:
        return qs.filter(placement__faculty_supervisor=user)
    if user.role == Roles.COMPANY_REP:
        return qs.filter(evaluator=user)
    if user.role == Roles.STUDENT:
        return qs.filter(student=user)
    return qs.none()


def intern_reports_visible_to(user):
    """HU "Evaluation of Intern" forms. Company: the ones they wrote. Student: about
    them. Faculty supervisor: for placements they supervise. Coordinator: all."""
    qs = InternEvaluationReport.objects.select_related(
        "application", "application__listing", "placement", "student", "company")
    if user.is_superuser or user.role == Roles.COORDINATOR:
        return qs
    if user.role == Roles.COMPANY_REP:
        return qs.filter(company=user)
    if user.role == Roles.STUDENT:
        return qs.filter(student=user)
    if user.role == Roles.SUPERVISOR:
        return qs.filter(placement__faculty_supervisor=user)
    return qs.none()


def faculty_supervisors():
    return (
        User.objects.filter(role=Roles.SUPERVISOR, is_active=True)
        .annotate(active_students=Count(
            "supervised_placements",
            filter=Q(supervised_placements__status=Placement.Status.APPROVED)))
        .order_by("last_name", "first_name", "username")
    )


def placement_counts():
    counts = dict(
        Placement.objects.values_list("status").annotate(n=Count("id")).values_list("status", "n"))
    return {status: counts.get(status, 0) for status, _label in Placement.Status.choices}
