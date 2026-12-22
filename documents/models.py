from django.db import models
from django.conf import settings
from django.utils import timezone


class Placement(models.Model):
    """A student's internship placement.

    Lifecycle (STH-46/47):
      company accepts an application -> PROPOSED
      coordinator decides            -> APPROVED or REJECTED
      coordinator assigns a faculty supervisor to an APPROVED placement
      coordinator marks it           -> COMPLETED when the internship ends
    An APPROVED placement is "active": the student can submit progress reports.
    """

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        COMPLETED = "completed", "Completed"

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete = models.CASCADE,
        related_name= "placements",
    )
    company_name = models.CharField(max_length=150)
    title = models.CharField(max_length=150)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    # Where the placement came from
    application = models.OneToOneField(
        "internships.InternshipApplication",
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="placement",
    )
    internship = models.ForeignKey(
        "dashboards.Internship",
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="placements",
    )

    # Coordinator decision (STH-46)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PROPOSED)
    decision_note = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="placement_decisions",
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    # Faculty supervisor assignment (STH-47)
    faculty_supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="supervised_placements",
        limit_choices_to={"role": "supervisor"},
    )
    supervisor_assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="+",
    )
    supervisor_assigned_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student} - {self.title} at {self.company_name}"

    @property
    def is_active(self):
        return self.status == self.Status.APPROVED

    @property
    def company_user(self):
        """The company representative who owns the internship, if known."""
        return self.internship.company if self.internship_id else None


def document_upload_path(instance, filename):
    return f"documents/placement_{instance.placement_id}/{filename}"

class Document(models.Model):
    DOCUMENT_TYPES = [
        ("offer_letter", "Offer letter"),
        ("agreement", "Internship Agreement"),
        ("progress_report","Progress Report"),
        ("final_report","Final Report"),
        ("other","Other"),
    ]

    placement = models.ForeignKey(
        Placement,
        on_delete=models.CASCADE,
        related_name="documents",
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="uploaded_documents",
    )

    document_type = models.CharField(max_length=30 , choices=DOCUMENT_TYPES )
    file = models.FileField (upload_to=document_upload_path)
    original_name = models.CharField(max_length= 255, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_document_type_display()} - {self.placement}"
