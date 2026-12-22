"""Read-only queries behind the coordinator's pages (and the assistant's coordinator tools).

A placement is an application with status "Accepted"; its placement_status says
where the coordinator's decision stands.
"""
from django.db.models import Case, CharField, Count, Q, Value, When

from accounts.models import Roles, User
from internships.models import Evaluation, InternshipApplication

App = InternshipApplication
PENDING, APPROVED, REJECTED, COMPLETED = (
    App.PLACEMENT_PENDING, App.PLACEMENT_APPROVED, App.PLACEMENT_REJECTED, App.PLACEMENT_COMPLETED)
PLACED = (APPROVED, COMPLETED)


# ---------------- Placements ----------------

def placements():
    """Every placement, with what the coordinator's pages show about it."""
    return (
        App.objects.filter(status="Accepted")
        .select_related("listing", "listing__company", "student", "student__user", "evaluation")
        .prefetch_related("student__student_skills__skill")
    )


def pending_placements():
    """Waiting for the coordinator, oldest first (by when the company accepted)."""
    return placements().filter(placement_status=PENDING).order_by("status_updated_at", "applied_at")


def approved_without_evaluation():
    return (placements().filter(placement_status=APPROVED, evaluation__isnull=True)
            .order_by("placement_decided_at"))


def ready_to_complete():
    """Approved placements whose evaluation is in: the coordinator can complete them."""
    return (placements().filter(placement_status=APPROVED, evaluation__isnull=False)
            .order_by("evaluation__submitted_at"))


def search_placements(queryset, query):
    """Every word must match the student's name or the company's name."""
    for word in (query or "").split()[:5]:
        queryset = queryset.filter(
            Q(student__full_name__icontains=word)
            | Q(student__user__first_name__icontains=word)
            | Q(student__user__last_name__icontains=word)
            | Q(student__user__username__icontains=word)
            | Q(listing__company__company_name__icontains=word)
            | Q(listing__company__username__icontains=word))
    return queryset


def placed_elsewhere(applications):
    """{student_id: [other Approved/Completed placements]} for the students of
    `applications`, so a decision can warn that the student is already placed."""
    applications = list(applications)
    student_ids = {a.student_id for a in applications}
    found = {}
    placed = (placements().filter(student_id__in=student_ids, placement_status__in=PLACED)
              .order_by("placement_decided_at"))
    for other in placed:
        found.setdefault(other.student_id, []).append(other)
    return {a.pk: [o for o in found.get(a.student_id, []) if o.pk != a.pk] for a in applications}


# ---------------- Students ----------------

STUDENT_STATUSES = [
    ("completed", "Completed"),
    ("placed", "Placed"),
    ("awaiting", "Awaiting approval"),
    ("rejected", "Placement rejected"),
    ("applied", "Applied"),
    ("none", "No application"),
]
STUDENT_STATUS_LABELS = dict(STUDENT_STATUSES)
# Groups used by the dashboard cards
STUDENT_GROUPS = {
    "has_placement": ("Placed students (placed or completed)", ("completed", "placed")),
    "no_placement": ("Students with no placement", ("awaiting", "rejected", "applied", "none")),
}


def students():
    # Superusers are administrators, even when their role was left at the "student" default
    return User.objects.filter(role=Roles.STUDENT, is_active=True, is_superuser=False)


def students_with_status():
    """Each student with `placement_state`: the first rule that applies, in the
    order of STUDENT_STATUSES."""
    apps = "profile__internshipapplication"
    accepted = Q(**{f"{apps}__status": "Accepted"})

    def placement_count(status):
        return Count(apps, filter=accepted & Q(**{f"{apps}__placement_status": status}), distinct=True)

    return (
        students()
        .select_related("profile")
        .annotate(
            n_completed=placement_count(COMPLETED),
            n_approved=placement_count(APPROVED),
            n_awaiting=placement_count(PENDING),
            n_rejected=placement_count(REJECTED),
            n_applications=Count(apps, distinct=True),
        )
        .annotate(placement_state=Case(
            When(n_completed__gt=0, then=Value("completed")),
            When(n_approved__gt=0, then=Value("placed")),
            When(n_awaiting__gt=0, then=Value("awaiting")),
            When(n_rejected__gt=0, then=Value("rejected")),
            When(n_applications__gt=0, then=Value("applied")),
            default=Value("none"),
            output_field=CharField(),
        ))
    )


def filter_students(queryset, status="", query=""):
    if status in STUDENT_STATUS_LABELS:
        queryset = queryset.filter(placement_state=status)
    elif status in STUDENT_GROUPS:
        queryset = queryset.filter(placement_state__in=STUDENT_GROUPS[status][1])
    for word in (query or "").split()[:5]:
        queryset = queryset.filter(
            Q(first_name__icontains=word) | Q(last_name__icontains=word)
            | Q(username__icontains=word) | Q(email__icontains=word)
            | Q(profile__full_name__icontains=word))
    return queryset


def placed_student_count():
    return students().filter(
        profile__internshipapplication__status="Accepted",
        profile__internshipapplication__placement_status__in=PLACED,
    ).distinct().count()


# ---------------- Evaluations ----------------

def evaluations():
    return Evaluation.objects.select_related(
        "application", "application__listing", "application__listing__company",
        "application__student", "application__student__user")


# ---------------- Dashboard ----------------

def dashboard_counts():
    all_placements = App.objects.filter(status="Accepted")
    total_students = students().count()
    placed = placed_student_count()
    return {
        "waiting": all_placements.filter(placement_status=PENDING).count(),
        "approved": all_placements.filter(placement_status=APPROVED).count(),
        "completed": all_placements.filter(placement_status=COMPLETED).count(),
        "placed_students": placed,
        "unplaced_students": total_students - placed,
        "evaluations_received": all_placements.filter(
            placement_status=APPROVED, evaluation__isnull=False).count(),
        "evaluations_missing": all_placements.filter(
            placement_status=APPROVED, evaluation__isnull=True).count(),
    }
