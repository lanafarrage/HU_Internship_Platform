"""Business logic for internship applications (STH-45 and the student's own actions).

Every function takes the acting user and checks role + ownership itself, so the
same rules apply whether it is called from a view or from the AI action layer.
"""
import os

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from dashboards.models import Internship
from documents.models import Placement
from profiles.models import StudentProfile

from .models import Evaluation, InternshipApplication, InternshipReapplication
from .recommender import parse_skills, skill_match

PENDING, INTERVIEW, ACCEPTED, REJECTED, WITHDRAWN = (
    "Pending", "Interview", "Accepted", "Rejected", "Withdrawn")
# A student can withdraw while the company is still deciding
WITHDRAWABLE_STATUSES = (PENDING, INTERVIEW)
REMOVED = "Removed"


# ---------------- Data access (scoped querysets) ----------------

def applications_for_company(company_user):
    """Applications to this company's own internships only."""
    return (
        InternshipApplication.objects
        .filter(listing__company=company_user, listing__removed_at__isnull=True)
        .exclude(status=REMOVED)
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
        return (application.listing.company_id == user.pk and application.listing.removed_at is None
                and application.status not in (WITHDRAWN, REMOVED))
    if user.role == Roles.STUDENT:
        return application.student.user_id == user.pk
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

PROTECTED_LISTING_MESSAGE = (
    "This listing has placement or evaluation records. Close it to stop accepting applications."
)


def deletable_internships(company_user):
    """Company listings that can be removed without losing placement history."""
    require_role(company_user, Roles.COMPANY_REP)
    protected_applications = InternshipApplication.objects.filter(
        Q(evaluation__isnull=False) | Q(placement__isnull=False)
        | ~Q(placement_status=InternshipApplication.PLACEMENT_PENDING)
    )
    return Internship.objects.filter(company=company_user, removed_at__isnull=True).exclude(
        pk__in=protected_applications.values("listing_id"),
    ).exclude(
        pk__in=Placement.objects.filter(internship_id__isnull=False).values("internship_id"),
    )


def _locked_deletable_internship(company_user, listing_id, expected_application_ids=None):
    """Remove an owned listing after rechecking its placement records under lock."""
    require_role(company_user, Roles.COMPANY_REP)
    listings = Internship.objects.filter(company=company_user, pk=listing_id, removed_at__isnull=True)
    # Take a write lock before reading dependent records, including on SQLite.
    if not listings.update(updated_at=F("updated_at")):
        raise PermissionDenied("You can only delete your own internship listings.")
    application_ids = list(InternshipApplication.objects.filter(listing_id=listing_id)
                           .select_for_update().order_by("pk").values_list("pk", flat=True))
    if expected_application_ids is not None and application_ids != expected_application_ids:
        raise ValidationError("The applications for this listing changed. Ask again to review the updated deletion.")
    listing = deletable_internships(company_user).filter(pk=listing_id).first()
    if listing is None:
        raise ValidationError(PROTECTED_LISTING_MESSAGE)
    return listing


@transaction.atomic
def delete_internship(company_user, listing_id):
    _locked_deletable_internship(company_user, listing_id).delete()


def removable_internships(company_user):
    return deletable_internships(company_user).exclude(applications__status=ACCEPTED)


@transaction.atomic
def remove_internship(company_user, listing_id, *, expected_application_ids):
    listing = _locked_deletable_internship(company_user, listing_id, expected_application_ids)
    if listing.applications.filter(status=ACCEPTED).exists():
        raise ValidationError(PROTECTED_LISTING_MESSAGE)
    listing.is_open = False
    listing.removed_at = timezone.now()
    listing.save(update_fields=["is_open", "removed_at", "updated_at"])


def _company_application(actor, application_id):
    application = (
        InternshipApplication.objects.select_for_update()
        .select_related("listing", "listing__company", "student", "student__user")
        .filter(pk=application_id, listing__company=actor, listing__removed_at__isnull=True)
        .exclude(status=REMOVED)
        .first()
    )
    if application is None:
        # Either it doesn't exist or it belongs to another company.
        raise PermissionDenied("You can only manage applicants on your own listings.")
    if application.status == WITHDRAWN:
        raise ValidationError("The student withdrew this application.")
    if application.placement_decided:
        # The coordinator's decision is final for the company.
        raise ValidationError(
            f"The coordinator already {application.get_placement_status_display().lower()} this placement, "
            "so its status can't be changed here. Please contact the internship coordinator.")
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
    return application


# ---------------- Company: evaluating an intern ----------------

EVALUATION_FIELDS = (*Evaluation.RATING_FIELDS, "comments", "would_hire")


def can_evaluate(company_user, application):
    """A company evaluates its own approved placements, once."""
    return (application.listing.company_id == company_user.pk
            and application.status == ACCEPTED
            and application.placement_status == InternshipApplication.PLACEMENT_APPROVED
            and application.evaluation_or_none is None)


@transaction.atomic
def submit_evaluation(company_user, application_id, data):
    """The company evaluates an intern on one of its own approved placements.
    One evaluation per placement; it can't be edited or deleted afterwards."""
    require_role(company_user, Roles.COMPANY_REP)
    application = (
        InternshipApplication.objects.select_for_update()
        .filter(pk=application_id, listing__company=company_user)
        .first()
    )
    if application is None:
        raise PermissionDenied("You can only evaluate interns on your own internships.")
    if (application.status != ACCEPTED
            or application.placement_status != InternshipApplication.PLACEMENT_APPROVED):
        raise ValidationError("You can evaluate an intern once the coordinator has approved the placement.")
    already = ValidationError("You already evaluated this intern. An evaluation can't be changed.")
    if Evaluation.objects.filter(application=application).exists():
        raise already

    values = {name: data.get(name) for name in EVALUATION_FIELDS}
    for name in Evaluation.RATING_FIELDS:
        if values[name] not in (1, 2, 3, 4, 5):
            raise ValidationError("Rate every item from 1 to 5.")
    if values["would_hire"] not in (True, False):
        raise ValidationError("Say whether you would hire this student.")
    values["comments"] = (values["comments"] or "").strip()
    if not values["comments"]:
        raise ValidationError("Add a few comments about the intern.")
    try:
        with transaction.atomic():
            return Evaluation.objects.create(application=application, **values)
    except IntegrityError:          # two submissions at the same moment
        raise already


def evaluation_visible_to(user, application_id):
    """The evaluation of a placement, if this user may read it: the company that
    wrote it, the coordinator, or the student once the placement is Completed."""
    evaluation = (
        Evaluation.objects
        .select_related("application", "application__listing", "application__listing__company",
                        "application__student", "application__student__user")
        .filter(application_id=application_id)
        .first()
    )
    if evaluation is None or not (user.is_authenticated and user.is_active):
        return None
    application = evaluation.application
    if user.is_superuser or user.role == Roles.COORDINATOR:
        return evaluation
    if user.role == Roles.COMPANY_REP and application.listing.company_id == user.pk:
        return evaluation
    if (user.role == Roles.STUDENT and application.student.user_id == user.pk
            and application.placement_status == InternshipApplication.PLACEMENT_COMPLETED):
        return evaluation
    return None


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


ARCHIVABLE_STATUSES = (REJECTED, WITHDRAWN, REMOVED)


@transaction.atomic
def archive_application(student_user, application_id):
    """Hide a finished (rejected or withdrawn) application from the student's list."""
    application = _own_application(student_user, application_id)
    if application.status not in ARCHIVABLE_STATUSES:
        raise ValidationError("Only finished applications can be archived.")
    application.archived_by_student = True
    application.save(update_fields=["archived_by_student"])
    return application


@transaction.atomic
def unarchive_application(student_user, application_id):
    """Restore an application to the student's main list."""
    application = _own_application(student_user, application_id)
    application.archived_by_student = False
    application.save(update_fields=["archived_by_student"])
    return application


def application_availability(student_user, listing_id=None):
    """Return the application state for each listing with student history."""
    applications = InternshipApplication.objects.filter(student__user=student_user)
    retries = InternshipReapplication.objects.filter(student__user=student_user)
    if listing_id is not None:
        applications = applications.filter(listing_id=listing_id)
        retries = retries.filter(listing_id=listing_id)
    used = set(retries.values_list("listing_id", flat=True))
    states = dict.fromkeys(used, "withdrawn")
    for row in applications.order_by().values("listing_id").annotate(
        attempts=Count("pk"),
        current=Count("pk", filter=~Q(status__in=[WITHDRAWN, REMOVED])),
        removed=Count("pk", filter=Q(status=REMOVED)),
    ):
        pk = row["listing_id"]
        if row["current"]:
            states[pk] = "applied"
        elif row["removed"] and pk not in used:
            states[pk] = "removed"
        elif row["attempts"] == 1 and pk not in used:
            states[pk] = "reapply"
        else:
            states[pk] = "withdrawn"
    return states


@transaction.atomic
def submit_application(student_user, listing_id, *, uploaded_file=None, cover_letter=None, reapply=False):
    """Submit a first application or the single retry after a withdrawal."""
    require_role(student_user, Roles.STUDENT)
    profiles = StudentProfile.objects.filter(user=student_user)
    # Serialize submissions for this student, including on SQLite where row locks are unavailable.
    if not profiles.update(updated_at=F("updated_at")):
        raise ValidationError("Set up your student profile before applying.")
    profile = profiles.get()
    listing = Internship.objects.select_for_update().filter(
        pk=listing_id, is_open=True, deadline__gte=timezone.localdate()).first()
    if listing is None:
        raise ValidationError("This internship is no longer accepting applications.")

    state = application_availability(student_user, listing_id).get(listing_id)
    if state == "applied":
        raise ValidationError("You have already applied for this internship.")
    if state == "removed":
        raise ValidationError("The company removed your application for this internship.")
    if state == "withdrawn":
        raise ValidationError("You have already used your one chance to reapply.")
    if reapply != (state == "reapply"):
        raise ValidationError("Your application history changed. Review the internship and try again.")
    if not uploaded_file and not profile.cv:
        raise ValidationError("Please upload your CV before applying.")

    application = InternshipApplication.objects.create(
        listing=listing, student=profile, cover_letter=cover_letter)
    if reapply:
        InternshipReapplication.objects.create(listing=listing, student=profile, application=application)
    try:
        attach_cv(application, uploaded_file=uploaded_file, profile=profile)
        if uploaded_file and not profile.cv:
            uploaded_file.seek(0)
            profile.cv.save(os.path.basename(uploaded_file.name), uploaded_file, save=True)
    except OSError as exc:
        raise ValidationError("The CV could not be attached. Check your CV and try again.") from exc
    return application
