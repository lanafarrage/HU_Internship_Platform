"""Business rules for the coordinator's placement decisions.

A placement is an application the company marked "Accepted"; it becomes official
only when the coordinator approves it. Every function checks the actor's role,
locks the application row and validates the state change, so the rules hold
whether it is called from a view, a test or the assistant.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from internships.models import Evaluation, InternshipApplication

App = InternshipApplication
ACCEPTED = "Accepted"


def _locked_application(application_id):
    application = App.objects.select_for_update().filter(pk=application_id).first()
    if application is None:
        raise PermissionDenied("Placement not found.")
    return application


def _check_can_decide(application):
    if application.status != ACCEPTED:
        raise ValidationError(
            "Only applications the company has accepted can be approved or rejected.")
    if application.placement_status != App.PLACEMENT_PENDING:
        raise ValidationError(
            f"This placement was already {application.get_placement_status_display().lower()}.")


def _decide(application, placement_status, note):
    application.placement_status = placement_status
    application.placement_note = note
    application.placement_decided_at = timezone.now()
    application.save(update_fields=["placement_status", "placement_note", "placement_decided_at"])
    return application


@transaction.atomic
def approve_placement(coordinator, application_id, note=""):
    """Approve an accepted application: the placement becomes official."""
    require_role(coordinator, Roles.COORDINATOR)
    application = _locked_application(application_id)
    _check_can_decide(application)
    return _decide(application, App.PLACEMENT_APPROVED, (note or "").strip())


@transaction.atomic
def reject_placement(coordinator, application_id, reason):
    """Reject an accepted application. The reason is required: the student sees it."""
    require_role(coordinator, Roles.COORDINATOR)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Give a reason for rejecting this placement. The student will see it.")
    application = _locked_application(application_id)
    _check_can_decide(application)
    return _decide(application, App.PLACEMENT_REJECTED, reason)


@transaction.atomic
def complete_placement(coordinator, application_id, result, comment=""):
    """Close an approved placement with Pass or Fail, once the company's evaluation is in."""
    require_role(coordinator, Roles.COORDINATOR)
    if result not in (App.RESULT_PASS, App.RESULT_FAIL):
        raise ValidationError("Choose Pass or Fail.")
    application = _locked_application(application_id)
    if application.status != ACCEPTED or application.placement_status != App.PLACEMENT_APPROVED:
        raise ValidationError("Only approved placements can be completed.")
    if not Evaluation.objects.filter(application=application).exists():
        raise ValidationError(
            "The company hasn't submitted its evaluation yet, so this placement can't be completed.")

    application.placement_status = App.PLACEMENT_COMPLETED
    application.final_result = result
    application.final_comment = (comment or "").strip()
    application.save(update_fields=["placement_status", "final_result", "final_comment"])
    return application
