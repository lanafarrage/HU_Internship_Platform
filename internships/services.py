"""Business logic for internship applications (STH-45 and the student's own actions).

Every function takes the acting user and checks role + ownership itself, so the
same rules apply whether it is called from a view or from the AI action layer.
"""
import os

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from documents.models import Placement

from .models import InternshipApplication
from .recommender import parse_skills, skill_match

PENDING, INTERVIEW, ACCEPTED, REJECTED, WITHDRAWN = (
    "Pending", "Interview", "Accepted", "Rejected", "Withdrawn")
# A student can withdraw while the company is still deciding
WITHDRAWABLE_STATUSES = (PENDING, INTERVIEW)


# ---------------- Data access (scoped querysets) ----------------

def applications_for_company(company_user):
    """Applications to this company's own internships only."""
    return (
        InternshipApplication.objects
        .filter(listing__company=company_user)
        .select_related("listing", "student", "student__user")
        .prefetch_related("student__student_skills__skill")
    )


# ---------------- Skill alignment (plain matching, no AI) ----------------

def skill_alignment(student_profile, listing):
    """How well a student's skills cover the internship's required skills.

    Returns {"score": 0-100 or None, "matched": [...], "missing": [...]}.
    The score is None when the listing names no required skills.
    Uses prefetched student_skills when available.
    """
    required = parse_skills(listing.required_skills)
    skills = [ss.skill.name for ss in student_profile.student_skills.all()]
    matched, missing = skill_match(skills, required)
    score = round(100 * len(matched) / len(required)) if required else None
    return {"score": score, "matched": matched, "missing": missing, "required": required}


def with_alignment(applications):
    """Attach .alignment to each application (for templates)."""
    applications = list(applications)
    for application in applications:
        application.alignment = skill_alignment(application.student, application.listing)
    return applications


# ---------------- CV sent with an application ----------------

def attach_cv(application, uploaded_file=None, profile=None):
    """Save a copy of the CV on the application: the uploaded file if one was
    given, otherwise the CV on the student's profile. Returns True if a CV was attached."""
    if uploaded_file:
        uploaded_file.seek(0)
        application.cv.save(os.path.basename(uploaded_file.name), uploaded_file, save=True)
        return True
    if profile is not None and profile.cv:
        with profile.cv.open("rb") as source:
            data = source.read()
        application.cv.save(os.path.basename(profile.cv.name), ContentFile(data), save=True)
        return True
    return False


def can_view_application_cv(user, application):
    if not (user.is_authenticated and user.is_active):
        return False
    if user.is_superuser or user.role == Roles.COORDINATOR:
        return True
    if user.role == Roles.COMPANY_REP:
        return application.listing.company_id == user.pk
    if user.role == Roles.STUDENT:
        return application.student.user_id == user.pk
    if user.role == Roles.SUPERVISOR:
        placement = Placement.objects.filter(application=application).first()
        return bool(placement and placement.faculty_supervisor_id == user.pk)
    return False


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


def _company_application(actor, application_id):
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
    placement = Placement.objects.filter(application=application).first()
    if placement and placement.status in (Placement.Status.APPROVED, Placement.Status.COMPLETED):
        raise ValidationError(
            "The coordinator already approved this placement, so its status can't be changed here. "
            "Please contact the internship coordinator.")
    return application


@transaction.atomic
def change_application_status(actor, application_id, new_status):
    """A company representative sets Pending / Interview / Accepted / Rejected on an
    application to one of *their own* internships.

    Accepted can be set straight away (no interview needed) or after an interview.
    Interview needs a slot: use schedule_interview() to pick one."""
    require_role(actor, Roles.COMPANY_REP)
    if new_status not in InternshipApplication.COMPANY_STATUSES:
        raise ValidationError("Choose Pending, Interview, Accepted or Rejected.")

    application = _company_application(actor, application_id)
    if application.status == new_status:
        return application
    if new_status == INTERVIEW and not application.has_interview:
        raise ValidationError("Schedule the interview first: pick a date and time for it.")

    fields = ["status", "status_updated_at"]
    if new_status == PENDING and application.has_interview:
        # "Undo" back to the start: the interview slot is cancelled too.
        application.clear_interview()
        fields += ["interview_at", "interview_mode", "interview_location", "interview_notes"]
    application.status = new_status
    application.status_updated_at = timezone.now()
    application.save(update_fields=fields)
    _sync_placement(application)
    return application


@transaction.atomic
def schedule_interview(actor, application_id, interview_at, mode, location="", notes=""):
    """Book (or move) an interview with an applicant before deciding.
    Sets the status to Interview; the student sees the slot on their applications page."""
    require_role(actor, Roles.COMPANY_REP)
    application = _company_application(actor, application_id)
    if application.status not in (PENDING, INTERVIEW):
        raise ValidationError(
            f"Interviews can only be scheduled before a decision (this applicant is {application.status.lower()}). "
            "Use Undo first if you want to interview them.")
    if interview_at is None or interview_at <= timezone.now():
        raise ValidationError("Pick an interview date and time in the future.")
    if mode not in dict(InternshipApplication.INTERVIEW_MODES):
        raise ValidationError("Choose in person, online or phone call.")

    application.interview_at = interview_at
    application.interview_mode = mode
    application.interview_location = (location or "").strip()
    application.interview_notes = (notes or "").strip()
    application.status = INTERVIEW
    application.status_updated_at = timezone.now()
    application.save()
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
    """A student withdraws one of their own applications the company hasn't decided on yet."""
    application = _own_application(student_user, application_id)
    if application.status not in WITHDRAWABLE_STATUSES:
        raise ValidationError(
            "Only applications that are pending or waiting for an interview can be withdrawn "
            f"(this one is {application.status.lower()}).")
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
