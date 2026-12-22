"""Old placement records: progress reports, faculty/company evaluations and the
HU "Evaluation of Intern" form (STH-48, STH-49, STH-50).

No longer used by the site. Placements now live on InternshipApplication
(placement_status) and the company's evaluation is internships.Evaluation; see the
coordinator app. These models stay so existing records remain readable in admin.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from documents.models import Placement


class ProgressReport(models.Model):
    """A periodic report a student submits during an active placement (STH-48),
    reviewed by the assigned faculty supervisor (STH-49)."""

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        REVIEWED = "reviewed", "Reviewed"
        NEEDS_REVISION = "needs_revision", "Needs revision"

    placement = models.ForeignKey(Placement, on_delete=models.CASCADE, related_name="progress_reports")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="progress_reports")

    title = models.CharField(max_length=150)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    hours_worked = models.PositiveIntegerField(null=True, blank=True)
    tasks_completed = models.TextField()
    challenges = models.TextField(blank=True)
    next_steps = models.TextField(blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUBMITTED)
    feedback = models.TextField(blank=True)
    feedback_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="report_feedback_given")
    feedback_at = models.DateTimeField(null=True, blank=True)

    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.title} ({self.student})"


RATING = [MinValueValidator(1), MaxValueValidator(5)]


class Evaluation(models.Model):
    """A formal evaluation of an intern by the company or the faculty supervisor (STH-50)."""

    class EvaluatorType(models.TextChoices):
        COMPANY = "company", "Company supervisor"
        FACULTY = "faculty", "Faculty supervisor"

    class Kind(models.TextChoices):
        MIDTERM = "midterm", "Midterm"
        FINAL = "final", "Final"

    placement = models.ForeignKey(Placement, on_delete=models.CASCADE, related_name="evaluations")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="evaluations_received")
    evaluator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="evaluations_given")
    evaluator_type = models.CharField(max_length=20, choices=EvaluatorType.choices)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.FINAL)

    technical_skills = models.PositiveSmallIntegerField(validators=RATING)
    communication = models.PositiveSmallIntegerField(validators=RATING)
    professionalism = models.PositiveSmallIntegerField(validators=RATING)
    teamwork = models.PositiveSmallIntegerField(validators=RATING)
    overall_rating = models.PositiveSmallIntegerField(validators=RATING)

    strengths = models.TextField()
    areas_for_improvement = models.TextField()
    comments = models.TextField(blank=True)

    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["placement", "evaluator", "kind"],
                name="one_evaluation_per_evaluator_and_kind",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} evaluation of {self.student} by {self.evaluator}"

    RATING_FIELDS = ("technical_skills", "communication", "professionalism", "teamwork", "overall_rating")

    @property
    def ratings(self):
        """[(label, value), ...] for templates."""
        return [(self._meta.get_field(f).verbose_name.capitalize(), getattr(self, f))
                for f in self.RATING_FIELDS]


class InternEvaluationReport(models.Model):
    """Haigazian University's "Evaluation of Intern" form, filled in online by the
    company for each accepted applicant (one report per application)."""

    class Frequency(models.IntegerChoices):
        SELDOM = 1, "Seldom"
        SOMETIMES = 2, "Sometimes"
        USUALLY = 3, "Usually"
        ALWAYS = 4, "Always"

    # (field name, statement) in the order of the university form
    SKILLS_AND_ABILITIES = [
        ("ability_to_learn", "Demonstrated the ability to learn"),
        ("works_independently", "Demonstrated the ability to work independently"),
        ("team_worker", "Demonstrated the ability to be a team worker"),
        ("problem_solving", "Demonstrated problem-solving ability"),
        ("thorough_work", "Performed assigned tasks thoroughly"),
        ("timely_completion", "Completed tasks in a timely manner"),
        ("oral_communication", "Communicated well orally"),
        ("written_communication", "Communicated well in writing"),
    ]
    PROFESSIONALISM = [
        ("relates_to_coworkers", "Related well to co-workers"),
        ("integrity", "Demonstrated integrity and good character"),
        ("professional_attitude", "Had a professional attitude"),
        ("attendance", "Attended regularly"),
        ("punctuality", "Was punctual"),
        ("dependability", "Was dependable"),
        ("appropriate_dress", "Dressed appropriately"),
    ]
    RATING_SECTIONS = [
        ("Skills and abilities", SKILLS_AND_ABILITIES),
        ("Professionalism", PROFESSIONALISM),
    ]

    application = models.OneToOneField(
        "internships.InternshipApplication", on_delete=models.CASCADE,
        related_name="evaluation_report")
    placement = models.ForeignKey(
        Placement, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="intern_reports")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="intern_reports_received")
    company = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="intern_reports_given")

    # Internship organization
    organization_name = models.CharField(
        "Name of organization (and department, if applicable)", max_length=200)
    organization_work_type = models.CharField("Type of work done by organization", max_length=255)
    supervisor_name = models.CharField("Supervisor name", max_length=150)
    supervisor_position = models.CharField("Position", max_length=150)
    supervisor_email = models.EmailField("Email")
    supervisor_phone = models.CharField("Tel. no. & ext.", max_length=50, blank=True)

    # Intern information
    intern_name = models.CharField("Name of intern", max_length=150)
    tasks_done = models.TextField("Tasks done by intern")

    # Evaluation of intern (Seldom / Sometimes / Usually / Always)
    ability_to_learn = models.PositiveSmallIntegerField(choices=Frequency.choices)
    works_independently = models.PositiveSmallIntegerField(choices=Frequency.choices)
    team_worker = models.PositiveSmallIntegerField(choices=Frequency.choices)
    problem_solving = models.PositiveSmallIntegerField(choices=Frequency.choices)
    thorough_work = models.PositiveSmallIntegerField(choices=Frequency.choices)
    timely_completion = models.PositiveSmallIntegerField(choices=Frequency.choices)
    oral_communication = models.PositiveSmallIntegerField(choices=Frequency.choices)
    written_communication = models.PositiveSmallIntegerField(choices=Frequency.choices)
    relates_to_coworkers = models.PositiveSmallIntegerField(choices=Frequency.choices)
    integrity = models.PositiveSmallIntegerField(choices=Frequency.choices)
    professional_attitude = models.PositiveSmallIntegerField(choices=Frequency.choices)
    attendance = models.PositiveSmallIntegerField(choices=Frequency.choices)
    punctuality = models.PositiveSmallIntegerField(choices=Frequency.choices)
    dependability = models.PositiveSmallIntegerField(choices=Frequency.choices)
    appropriate_dress = models.PositiveSmallIntegerField(choices=Frequency.choices)

    would_hire = models.BooleanField("Would you consider hiring this student intern in future?")
    comments = models.TextField("Your comments about the intern", blank=True)

    # Typing the full name stands in for the handwritten signature
    signature = models.CharField("Signature of supervisor (type your full name)", max_length=150)
    signed_on = models.DateField("Date")
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"Evaluation of {self.intern_name} by {self.organization_name}"

    @classmethod
    def rating_field_names(cls):
        return [name for _title, items in cls.RATING_SECTIONS for name, _label in items]

    @property
    def sections(self):
        """[(title, [(statement, value), ...]), ...] for templates."""
        return [(title, [(label, getattr(self, name)) for name, label in items])
                for title, items in self.RATING_SECTIONS]

    @property
    def average_score(self):
        values = [getattr(self, name) for name in self.rating_field_names()]
        return round(sum(values) / len(values), 1)

    @property
    def average_label(self):
        return self.Frequency(round(self.average_score)).label
