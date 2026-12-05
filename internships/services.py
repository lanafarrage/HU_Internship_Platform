"""Business logic for internship applications (STH-45 and the student's own actions).

Every function takes the acting user and checks role + ownership itself, so the
same rules apply whether it is called from a view or from the AI action layer.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from documents.models import Placement

from .models import InternshipApplication

PENDING, ACCEPTED, REJECTED, WITHDRAWN = "Pending", "Accepted", "Rejected", "Withdrawn"


# ---------------- Data access (scoped querysets) ----------------

def applications_for_company(company_user):
    """Applications to this company's own internships only."""
    return (
        InternshipApplication.objects
        .filter(listing__company=company_user)
        .select_related("listing", "student", "student__user")
    )


def applications_for_student(student_user, include_archived=False):
    qs = (
        InternshipApplication.objects
        .filter(student__user=student_user)
        .select_related("listing", "listing__company")
    )
    if not include_archived:
        qs = qs.filter(archived_by_student=False)
    return qs


# ---------------- Company representative ----------------

def _sync_placement(application):
    """Keep the proposed placement in step with the application status.

    Accepted  -> a PROPOSED placement waits for the coordinator (STH-46).
    Otherwise -> a placement the coordinator has not approved is withdrawn.
    """
    placement = Placement.objects.filter(application=application).first()

    if application.status == ACCEPTED:
        if placement is None:
            listing = application.listing
            Placement.objects.create(
                student=application.student.user,
                application=application,
                internship=listing,
                company_name=listing.company.company_name or listing.company.username,
                title=listing.title,
            )
        elif placement.status == Placement.Status.REJECTED:
            # The company accepted the student again: send it back for review.
            placement.status = Placement.Status.PROPOSED
            placement.decided_by = None
            placement.decided_at = None
            placement.decision_note = ""
            placement.save()
        return

    if placement and placement.status in (Placement.Status.PROPOSED, Placement.Status.REJECTED):
        placement.delete()


@transaction.atomic
def change_application_status(actor, application_id, new_status):
    """A company representative sets Pending / Accepted / Rejected on an
    application to one of *their own* internships."""
    require_role(actor, Roles.COMPANY_REP)
    if new_status not in InternshipApplication.COMPANY_STATUSES:
        raise ValidationError("Choose Pending, Accepted or Rejected.")

    application = (
        InternshipApplication.objects.select_for_update()
        .select_related("listing", "listing__company", "student", "student__user")
        .filter(pk=application_id, listing__company=actor)
        .first()
    )
    if application is None:
        # Either it doesn't exist or it belongs to another company.
        raise PermissionDenied("You can only manage applicants on your own listings.")

    if application.status == WITHDRAWN:
        raise ValidationError("The student withdrew this application.")
    if application.status == new_status:
        return application

    placement = Placement.objects.filter(application=application).first()
    if placement and placement.status in (Placement.Status.APPROVED, Placement.Status.COMPLETED):
        raise ValidationError(
            "The coordinator already approved this placement, so its status can't be changed here. "
            "Please contact the internship coordinator.")

    application.status = new_status
    application.status_updated_at = timezone.now()
    application.save(update_fields=["status", "status_updated_at"])
    _sync_placement(application)
    return application


# ---------------- Student ----------------

def _own_application(student_user, application_id):
    require_role(student_user, Roles.STUDENT)
    application = (
        InternshipApplication.objects.select_for_update()
        .filter(pk=application_id, student__user=student_user)
        .first()
    )
    if application is None:
        raise PermissionDenied("You can only manage your own applications.")
    return application


@transaction.atomic
def withdraw_application(student_user, application_id):
    """A student withdraws one of their own *pending* applications."""
    application = _own_application(student_user, application_id)
    if application.status != PENDING:
        raise ValidationError(
            f"Only pending applications can be withdrawn (this one is {application.status.lower()}).")
    application.status = WITHDRAWN
    application.status_updated_at = timezone.now()
    application.save(update_fields=["status", "status_updated_at"])
    return application


ARCHIVABLE_STATUSES = (REJECTED, WITHDRAWN)


@transaction.atomic
def archive_application(student_user, application_id):
    """Hide a finished (rejected or withdrawn) application from the student's list."""
    application = _own_application(student_user, application_id)
    if application.status not in ARCHIVABLE_STATUSES:
        raise ValidationError("Only rejected or withdrawn applications can be archived.")
    application.archived_by_student = True
    application.save(update_fields=["archived_by_student"])
    return application
