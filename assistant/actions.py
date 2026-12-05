"""Scoped record changes the AI may *propose* (business-logic layer).

Flow:
  1. The AI turns a request ("reject the 3 latest applicants for the front end
     role, it's full") into an action kind + parameters.
  2. propose() resolves the exact records with ORM queries filtered by the
     user's ownership, and saves an AIAction. Nothing is changed yet.
  3. The user sees the preview and clicks Confirm.
  4. confirm() re-checks role, ownership, expiry and each record's current
     state, then makes the change through the normal service functions.

The AI never chooses records directly: whatever it suggests is re-filtered here.
"""
from dataclasses import dataclass
from typing import Callable

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from dashboards.models import Internship
from internships import services as application_services
from internships.models import InternshipApplication

from .models import AIAction

Kind = AIAction.Kind
MAX_TARGETS = 50


@dataclass
class ActionSpec:
    role: str
    resolve: Callable          # (user, params) -> records to target (raises ValidationError if none)
    load: Callable             # (user, ids) -> queryset of those records still owned and still valid
    describe: Callable         # (record) -> dict(title, detail, status)
    execute: Callable          # (user, ids) -> result message


# ---------------- Company: reject applicants ----------------

def _own_listing(user, params):
    listing = Internship.objects.filter(pk=params.get("internship_id"), company=user).first()
    if listing is None:
        raise ValidationError("That internship isn't one of your listings.")
    return listing


def _resolve_reject(user, params):
    listing = _own_listing(user, params)
    pending = (InternshipApplication.objects
               .filter(listing=listing, status="Pending")
               .select_related("student", "listing")
               .order_by("-applied_at"))
    count = params.get("count")
    records = list(pending[:count] if count else pending[:MAX_TARGETS])
    if not records:
        raise ValidationError(f"“{listing.title}” has no pending applicants to reject.")
    return records


def _describe_application_for_company(application):
    return {
        "title": application.student.full_name,
        "detail": f"{application.listing.title} · applied {application.applied_at:%b %d, %Y %H:%M}",
        "status": application.status,
    }


def _load_reject(user, ids):
    return (InternshipApplication.objects
            .filter(pk__in=ids, listing__company=user, status="Pending")
            .select_related("student", "listing")
            .order_by("-applied_at"))


def _execute_reject(user, ids):
    done = 0
    for pk in _load_reject(user, ids).values_list("pk", flat=True):
        application_services.change_application_status(user, pk, "Rejected")
        done += 1
    skipped = len(ids) - done
    message = f"Rejected {done} applicant{'s' if done != 1 else ''}."
    if skipped:
        message += f" {skipped} skipped because their status changed since the preview."
    return message


# ---------------- Company: close (archive) a listing ----------------

def _resolve_close(user, params):
    listing = _own_listing(user, params)
    if not listing.is_open:
        raise ValidationError(f"“{listing.title}” is already closed.")
    return [listing]


def _load_close(user, ids):
    return Internship.objects.filter(pk__in=ids, company=user, is_open=True)


def _describe_listing(listing):
    return {
        "title": listing.title,
        "detail": f"{listing.location} · deadline {listing.deadline:%b %d, %Y} · "
                  f"{listing.applications.filter(status='Pending').count()} pending applicants",
        "status": "Open" if listing.is_open else "Closed",
    }


def _execute_close(user, ids):
    closed = _load_close(user, ids).update(is_open=False)
    return "Listing closed: students can no longer apply." if closed else "The listing was already closed."


# ---------------- Student: withdraw / archive own applications ----------------

def _student_apps(statuses):
    def load(user, ids):
        return (InternshipApplication.objects
                .filter(pk__in=ids, student__user=user, status__in=statuses, archived_by_student=False)
                .select_related("listing", "listing__company")
                .order_by("-applied_at"))

    def resolve(user, params):
        ids = [i for i in params.get("application_ids", []) if isinstance(i, int)][:MAX_TARGETS]
        records = list(load(user, ids))
        if not records:
            raise ValidationError("None of your applications can be changed that way.")
        return records
    return resolve, load


def _describe_application_for_student(application):
    company = application.listing.company
    return {
        "title": application.listing.title,
        "detail": f"{company.company_name or company.username} · applied {application.applied_at:%b %d, %Y}",
        "status": application.status,
    }


def _run_each(function, label):
    def execute(user, ids):
        done = 0
        for pk in ids:
            try:
                function(user, pk)
                done += 1
            except (ValidationError, PermissionDenied):
                pass          # state changed since the preview: skip it
        skipped = len(ids) - done
        message = f"{label} {done} application{'s' if done != 1 else ''}."
        if skipped:
            message += f" {skipped} skipped because they changed since the preview."
        return message
    return execute


_withdraw_resolve, _withdraw_load = _student_apps(["Pending"])
_archive_resolve, _archive_load = _student_apps(list(application_services.ARCHIVABLE_STATUSES))

SPECS = {
    Kind.REJECT_APPLICANTS: ActionSpec(
        Roles.COMPANY_REP, _resolve_reject, _load_reject,
        _describe_application_for_company, _execute_reject),
    Kind.CLOSE_LISTING: ActionSpec(
        Roles.COMPANY_REP, _resolve_close, _load_close, _describe_listing, _execute_close),
    Kind.WITHDRAW_APPLICATIONS: ActionSpec(
        Roles.STUDENT, _withdraw_resolve, _withdraw_load, _describe_application_for_student,
        _run_each(application_services.withdraw_application, "Withdrew")),
    Kind.ARCHIVE_APPLICATIONS: ActionSpec(
        Roles.STUDENT, _archive_resolve, _archive_load, _describe_application_for_student,
        _run_each(application_services.archive_application, "Archived")),
}


# ---------------- Public API ----------------

def propose(user, kind, instruction, params, explanation=""):
    """Save a proposal and its exact targets. Changes nothing."""
    spec = SPECS.get(kind)
    if spec is None:
        raise ValidationError("That action isn't supported.")
    require_role(user, spec.role)
    records = spec.resolve(user, params)
    return AIAction.objects.create(
        user=user, kind=kind, instruction=instruction[:1000], explanation=explanation[:1000],
        params=params, target_ids=[r.pk for r in records])


def preview_rows(action):
    """The exact records this action would change, re-read now: only ones the
    user still owns and that are still in a state the action applies to."""
    if action.status != AIAction.Status.PROPOSED:
        return []
    spec = SPECS[action.kind]
    return [spec.describe(r) for r in spec.load(action.user, action.target_ids)]


def get_own_action(user, action_id):
    action = AIAction.objects.filter(pk=action_id, user=user).first()
    if action is None:
        raise PermissionDenied("This action isn't yours.")
    return action


@transaction.atomic
def confirm(user, action_id):
    action = AIAction.objects.select_for_update().filter(pk=action_id, user=user).first()
    if action is None:
        raise PermissionDenied("This action isn't yours.")
    if action.status != AIAction.Status.PROPOSED:
        raise ValidationError(f"This action is already {action.get_status_display().lower()}.")
    if action.is_expired:
        action.status = AIAction.Status.EXPIRED
        action.decided_at = timezone.now()
        action.save(update_fields=["status", "decided_at"])
        raise ValidationError("This proposal expired. Please ask again.")

    spec = SPECS[action.kind]
    require_role(user, spec.role)
    action.result = spec.execute(user, list(action.target_ids))
    action.status = AIAction.Status.EXECUTED
    action.decided_at = timezone.now()
    action.save(update_fields=["result", "status", "decided_at"])
    return action


def cancel(user, action_id):
    action = get_own_action(user, action_id)
    if action.status == AIAction.Status.PROPOSED:
        action.status = AIAction.Status.CANCELLED
        action.decided_at = timezone.now()
        action.save(update_fields=["status", "decided_at"])
    return action
