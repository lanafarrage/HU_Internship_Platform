"""Database layer for the placement workflow (STH-48, STH-49, STH-50).

The Placement model itself lives in documents.models (it already existed and
documents are attached to it); this app adds what happens during a placement.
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
