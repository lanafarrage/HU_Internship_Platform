"""Record and reverse the database changes made by confirmed agent actions."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role, user_has_role
from dashboards.models import Internship
from internships.models import InternshipApplication, InternshipReapplication
from internships.services import WITHDRAWN
from profiles.models import StudentProfile

from .models import AIAction

Kind = AIAction.Kind
SUBMISSIONS = {Kind.APPLY_BEST, Kind.APPLY_NEAREST, Kind.APPLY_MATCHING}
COMPANY_STATUS_CHANGES = {Kind.DECIDE_APPLICANTS, Kind.ACCEPT_APPLICANTS, Kind.REJECT_APPLICANTS, Kind.RESET_APPLICANTS, Kind.DELETE_APPLICANTS}
STUDENT_CHANGES = SUBMISSIONS | {Kind.WITHDRAW_APPLICATIONS, Kind.ARCHIVE_APPLICATIONS}
LISTING_CHANGES = {Kind.CLOSE_LISTING, Kind.REOPEN_LISTING, Kind.DELETE_LISTING}
REVERSIBLE = STUDENT_CHANGES | COMPANY_STATUS_CHANGES | LISTING_CHANGES

APPLICATION_STATE = (
    "listing_id", "student_id", "status", "status_updated_at",
    "placement_status", "placement_decided_at", "archived_by_student",
)
INTERVIEW_FIELDS = ("interview_at", "interview_mode", "interview_location", "interview_notes")


def _role(kind):
    return Roles.STUDENT if kind in STUDENT_CHANGES else Roles.COMPANY_REP


def _records(action, ids):
    if action.kind in LISTING_CHANGES:
        return Internship.objects.filter(company=action.user, pk__in=ids).order_by("pk")
    applications = InternshipApplication.objects.filter(pk__in=ids).order_by("pk")
    if action.kind in STUDENT_CHANGES:
        return applications.filter(student__user=action.user)
    return applications.filter(listing__company=action.user)


def _fields(kind):
    if kind in LISTING_CHANGES:
        return ("is_open", "updated_at", "removed_at")
    if kind == Kind.RESET_APPLICANTS:
        return APPLICATION_STATE + INTERVIEW_FIELDS
    return APPLICATION_STATE


def _snapshot(record, fields):
    state = {}
    for field in fields:
        value = getattr(record, field)
        state[field] = value.isoformat() if hasattr(value, "isoformat") else value
    return state


def _restore_values(kind, before, after):
    if kind in SUBMISSIONS:
        return {"status": WITHDRAWN}
    if kind in LISTING_CHANGES:
        return {field: before[field] for field in ("is_open", "removed_at") if before[field] != after[field]}
    candidates = ("archived_by_student",) if kind == Kind.ARCHIVE_APPLICATIONS else ("status", *INTERVIEW_FIELDS)
    return {field: before[field] for field in candidates if before.get(field) != after.get(field)}


def execute(action, operation):
    """Take snapshots around the actual mutation in the confirmation transaction."""
    if action.kind not in REVERSIBLE:
        return operation(action.user, action.target_ids, action.params), []

    fields = _fields(action.kind)
    before = {}
    if action.kind not in SUBMISSIONS:
        before = {record.pk: _snapshot(record, fields) for record in
                  _records(action, action.target_ids).select_for_update()}

    result = operation(action.user, action.target_ids, action.params)
    ids = before
    if action.kind in SUBMISSIONS:
        result, ids = result

    changes = []
    for record in _records(action, ids):
        after = _snapshot(record, fields)
        restore = _restore_values(action.kind, before.get(record.pk), after)
        if restore:
            changes.append({"id": record.pk, "expected": after, "restore": restore})
    return result, changes


def _eligible(action, *, lock=False):
    changes = {change["id"]: change for change in action.undo_changes}
    queryset = _records(action, changes)
    if action.kind == Kind.WITHDRAW_APPLICATIONS:
        retries = InternshipReapplication.objects.filter(
            student_id=OuterRef("student_id"), listing_id=OuterRef("listing_id"),
        ).exclude(application_id=OuterRef("pk"))
        queryset = queryset.filter(~Exists(retries))
    if lock:
        queryset = queryset.select_for_update()
    elif action.kind not in LISTING_CHANGES:
        queryset = queryset.select_related("listing", "student")
    for record in queryset:
        change = changes[record.pk]
        if _snapshot(record, change["expected"]) == change["expected"]:
            yield record, change


def preview(action):
    require_role(action.user, _role(action.kind))
    if not action.can_undo or action.kind not in REVERSIBLE:
        return []
    queryset = _eligible(action)
    rows = []
    for record, change in queryset:
        if action.kind in LISTING_CHANGES:
            title = record.title
            current = "Removed" if record.removed_at else ("Open" if record.is_open else "Closed")
            restore_open = change["restore"].get("is_open", record.is_open) and record.deadline >= timezone.localdate()
            restored = "Open" if restore_open else "Closed"
        else:
            title = record.listing.title
            if action.kind in COMPANY_STATUS_CHANGES:
                title = f"{record.student.full_name} | {title}"
            current, restored = record.status, change["restore"].get("status", record.status)
            if action.kind == Kind.ARCHIVE_APPLICATIONS:
                current, restored = "Archived", "Visible in My applications"
        rows.append({"title": title, "current": current, "restored": restored})
    return rows


@transaction.atomic
def undo(user, action_id):
    allowed_kinds = [kind for kind in REVERSIBLE if user_has_role(user, _role(kind))]
    owned = AIAction.objects.filter(pk=action_id, user=user)
    # Claim with one conditional write, including on databases without row locks.
    claimed = (owned.filter(kind__in=allowed_kinds, status=AIAction.Status.EXECUTED)
               .exclude(undo_changes=[]).update(status=AIAction.Status.UNDONE))
    action = owned.first()
    if action is None:
        raise PermissionDenied("This action isn't yours.")
    require_role(user, _role(action.kind))
    if not claimed:
        raise ValidationError("This action cannot be undone.")

    if action.kind == Kind.WITHDRAW_APPLICATIONS:
        # Use the same student lock as submission so undo and reapply cannot race.
        StudentProfile.objects.select_for_update().filter(user=user).first()
    restored = 0
    for record, change in _eligible(action, lock=True):
        values = dict(change["restore"])
        if "status" in values:
            values["status_updated_at"] = timezone.now()
        if action.kind in LISTING_CHANGES:
            values["updated_at"] = timezone.now()
            if values.get("is_open") and record.deadline < timezone.localdate():
                values["is_open"] = False
        restored += _records(action, [record.pk]).filter(**change["expected"]).update(**values)
    if not restored:
        raise ValidationError("The affected records have changed or are no longer available.")
    skipped = len(action.undo_changes) - restored
    action.undo_result = f"Undone for {restored} record{'s' if restored != 1 else ''}."
    if skipped:
        action.undo_result += f" Skipped {skipped} because they changed or are no longer available."
    action.undone_at = timezone.now()
    action.save(update_fields=["undo_result", "undone_at"])
    return action
