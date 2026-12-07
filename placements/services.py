"""Business logic for placements, progress reports and evaluations
(STH-46, STH-47, STH-48, STH-49, STH-50).

Each function checks the actor's role *and* their relationship to the record,
then validates the state change. Views only translate HTTP <-> these calls.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Roles, User
from accounts.permissions import require_role
from documents.models import Placement

from .models import Evaluation, InternEvaluationReport, ProgressReport

Status = Placement.Status


def _model_fields(model, names, data):
    """Pick `names` from data; a missing optional value gets the model field's default."""
    values = {}
    for name in names:
        value = data.get(name)
        if value is None:
            value = model._meta.get_field(name).get_default()
        values[name] = value
    return values


def _locked_placement(placement_id):
    placement = Placement.objects.select_for_update().filter(pk=placement_id).first()
    if placement is None:
        raise PermissionDenied("Placement not found.")
    return placement


# ---------------- Coordinator: approval (STH-46) ----------------

@transaction.atomic
def decide_placement(coordinator, placement_id, decision, note=""):
    require_role(coordinator, Roles.COORDINATOR)
    if decision not in (Status.APPROVED, Status.REJECTED):
        raise ValidationError("Choose Approve or Reject.")

    placement = _locked_placement(placement_id)
    if placement.status != Status.PROPOSED:
        raise ValidationError(
            f"This placement was already {placement.get_status_display().lower()}.")
    if decision == Status.REJECTED and not note.strip():
        raise ValidationError("Please give a reason when rejecting a placement.")

    placement.status = decision
    placement.decision_note = note.strip()
    placement.decided_by = coordinator
    placement.decided_at = timezone.now()
    placement.save()
    return placement


@transaction.atomic
def complete_placement(coordinator, placement_id):
    require_role(coordinator, Roles.COORDINATOR)
    placement = _locked_placement(placement_id)
    if placement.status != Status.APPROVED:
        raise ValidationError("Only approved placements can be marked as completed.")
    placement.status = Status.COMPLETED
    placement.save(update_fields=["status"])
    return placement


# ---------------- Coordinator: supervisor assignment (STH-47) ----------------

@transaction.atomic
def assign_supervisor(coordinator, placement_id, supervisor_id):
    require_role(coordinator, Roles.COORDINATOR)
    placement = _locked_placement(placement_id)
    if placement.status != Status.APPROVED:
        raise ValidationError("A supervisor can only be assigned to an approved placement.")

    supervisor = User.objects.filter(
        pk=supervisor_id, role=Roles.SUPERVISOR, is_active=True).first()
    if supervisor is None:
        raise ValidationError("Choose an active faculty supervisor.")

    placement.faculty_supervisor = supervisor
    placement.supervisor_assigned_by = coordinator
    placement.supervisor_assigned_at = timezone.now()
    placement.save()
    return placement


# ---------------- Student: progress reports (STH-48) ----------------

REPORT_FIELDS = ("title", "period_start", "period_end", "hours_worked",
                 "tasks_completed", "challenges", "next_steps")


@transaction.atomic
def submit_progress_report(student, placement_id, data):
    require_role(student, Roles.STUDENT)
    placement = Placement.objects.filter(pk=placement_id, student=student).first()
    if placement is None:
        raise PermissionDenied("You can only report on your own placements.")
    if not placement.is_active:
        raise ValidationError("Progress reports can only be submitted for an active (approved) placement.")

    start, end = data.get("period_start"), data.get("period_end")
    if start and end and end < start:
        raise ValidationError("The period end date must be after its start date.")

    fields = _model_fields(ProgressReport, REPORT_FIELDS, data)
    return ProgressReport.objects.create(placement=placement, student=student, **fields)


# ---------------- Faculty supervisor: feedback (STH-49) ----------------

FEEDBACK_STATUSES = (ProgressReport.Status.REVIEWED, ProgressReport.Status.NEEDS_REVISION)


@transaction.atomic
def give_report_feedback(supervisor, report_id, feedback, status=ProgressReport.Status.REVIEWED):
    require_role(supervisor, Roles.SUPERVISOR)
    report = (
        ProgressReport.objects.select_for_update()
        .filter(pk=report_id, placement__faculty_supervisor=supervisor)
        .first()
    )
    if report is None:
        raise PermissionDenied("You can only review reports from students assigned to you.")
    if not feedback.strip():
        raise ValidationError("Feedback can't be empty.")
    if status not in FEEDBACK_STATUSES:
        raise ValidationError("Choose Reviewed or Needs revision.")

    report.feedback = feedback.strip()
    report.status = status
    report.feedback_by = supervisor
    report.feedback_at = timezone.now()
    report.save()
    return report


# ---------------- Company / faculty supervisor: evaluations (STH-50) ----------------

def evaluator_type_for(user, placement):
    """Which kind of evaluator this user is for this placement, or None."""
    if not user.is_authenticated:
        return None
    if user.role == Roles.SUPERVISOR and placement.faculty_supervisor_id == user.pk:
        return Evaluation.EvaluatorType.FACULTY
    if (user.role == Roles.COMPANY_REP and placement.internship_id
            and placement.internship.company_id == user.pk):
        return Evaluation.EvaluatorType.COMPANY
    return None


EVALUATION_FIELDS = ("kind", "technical_skills", "communication", "professionalism",
                     "teamwork", "overall_rating", "strengths", "areas_for_improvement", "comments")


@transaction.atomic
def submit_evaluation(evaluator, placement_id, data):
    require_role(evaluator, Roles.SUPERVISOR, Roles.COMPANY_REP)
    placement = Placement.objects.select_related("internship").filter(pk=placement_id).first()
    evaluator_type = evaluator_type_for(evaluator, placement) if placement else None
    if evaluator_type is None:
        raise PermissionDenied("You can only evaluate interns assigned to you.")
    if placement.status not in (Status.APPROVED, Status.COMPLETED):
        raise ValidationError("Only interns on an approved placement can be evaluated.")

    fields = _model_fields(Evaluation, EVALUATION_FIELDS, data)
    if fields["kind"] not in Evaluation.Kind.values:
        raise ValidationError("Choose Midterm or Final.")
    duplicate = ValidationError(
        f"You already submitted a {Evaluation.Kind(fields['kind']).label.lower()} evaluation for this intern.")
    if Evaluation.objects.filter(placement=placement, evaluator=evaluator, kind=fields["kind"]).exists():
        raise duplicate
    try:
        with transaction.atomic():
            return Evaluation.objects.create(
                placement=placement, student=placement.student, evaluator=evaluator,
                evaluator_type=evaluator_type, **fields)
    except IntegrityError:          # two submissions at the same moment
        raise duplicate


# ---------------- Company: HU "Evaluation of Intern" form ----------------

INTERN_REPORT_FIELDS = (
    "organization_name", "organization_work_type", "supervisor_name", "supervisor_position",
    "supervisor_email", "supervisor_phone", "tasks_done",
    *InternEvaluationReport.rating_field_names(),
    "would_hire", "comments", "signature", "signed_on",
)


def _accepted_application_for(company_user, application_id):
    from internships.models import InternshipApplication
    application = (
        InternshipApplication.objects
        .select_related("listing", "student", "student__user")
        .filter(pk=application_id, listing__company=company_user)
        .first()
    )
    if application is None:
        raise PermissionDenied("You can only evaluate applicants on your own internships.")
    if application.status != "Accepted":
        raise ValidationError("The evaluation form is for accepted applicants (your interns).")
    return application


def intern_report_initial(company_user, application):
    """Pre-fill what the platform already knows; the company checks and completes it."""
    return {
        "organization_name": company_user.company_name,
        "organization_work_type": application.listing.category,
        "supervisor_name": company_user.get_full_name(),
        "supervisor_email": company_user.email,
        "intern_name": application.student.full_name,
        "signature": company_user.get_full_name(),
        "signed_on": timezone.localdate(),
    }


@transaction.atomic
def submit_intern_report(company_user, application_id, data):
    """A company representative files the university's evaluation form for one of
    their accepted applicants. One report per applicant; it can't be changed after."""
    require_role(company_user, Roles.COMPANY_REP)
    application = _accepted_application_for(company_user, application_id)
    if InternEvaluationReport.objects.filter(application=application).exists():
        raise ValidationError("You already submitted the evaluation form for this intern.")

    values = {name: data.get(name) for name in INTERN_REPORT_FIELDS}
    for name in InternEvaluationReport.rating_field_names():
        if values[name] not in InternEvaluationReport.Frequency.values:
            raise ValidationError("Answer every statement with Seldom, Sometimes, Usually or Always.")
    if values["would_hire"] not in (True, False):
        raise ValidationError("Say whether you would consider hiring this intern.")
    for name in ("comments", "supervisor_phone"):
        values[name] = values[name] or ""

    placement = Placement.objects.filter(application=application).first()
    try:
        with transaction.atomic():
            return InternEvaluationReport.objects.create(
                application=application,
                placement=placement,
                student=application.student.user,
                company=company_user,
                intern_name=application.student.full_name,   # never taken from the browser
                **values,
            )
    except IntegrityError:          # two submissions at the same moment
        raise ValidationError("You already submitted the evaluation form for this intern.")
