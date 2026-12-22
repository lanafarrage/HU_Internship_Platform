from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


def application_cv_path(instance, filename):
    return f"application_cvs/listing_{instance.listing_id}/{filename}"


class InternshipApplication(models.Model):
    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Interview', 'Interview'),
        ('Accepted', 'Accepted'),
        ('Rejected', 'Rejected'),
        ('Withdrawn', 'Withdrawn'),
        ('Removed', 'Removed by company'),
    ]
    # The statuses a company representative may set (STH-45).
    # "Interview" needs an interview slot (date and time) first.
    COMPANY_STATUSES = ('Pending', 'Interview', 'Accepted', 'Rejected')

    # Placement: an Accepted application becomes official only when the coordinator approves it.
    PLACEMENT_PENDING = 'Pending'
    PLACEMENT_APPROVED = 'Approved'
    PLACEMENT_REJECTED = 'Rejected'
    PLACEMENT_COMPLETED = 'Completed'
    PLACEMENT_STATUS_CHOICES = [
        (PLACEMENT_PENDING, 'Pending'),
        (PLACEMENT_APPROVED, 'Approved'),
        (PLACEMENT_REJECTED, 'Rejected'),
        (PLACEMENT_COMPLETED, 'Completed'),
    ]
    # Once the coordinator has decided, the company can no longer change the application.
    PLACEMENT_DECIDED = (PLACEMENT_APPROVED, PLACEMENT_REJECTED, PLACEMENT_COMPLETED)

    RESULT_PASS = 'Pass'
    RESULT_FAIL = 'Fail'
    FINAL_RESULT_CHOICES = [(RESULT_PASS, 'Pass'), (RESULT_FAIL, 'Fail')]

    INTERVIEW_MODES = [
        ('in_person', 'In person'),
        ('online', 'Online'),
        ('phone', 'Phone call'),
    ]

    listing = models.ForeignKey('dashboards.Internship', on_delete=models.CASCADE, related_name='applications')
    student = models.ForeignKey('profiles.StudentProfile', on_delete=models.CASCADE)
    cover_letter = models.TextField(blank=True, null=True)
    # A copy of the student's CV, sent with the application. Later changes to the
    # profile CV don't change what the company received.
    cv = models.FileField(upload_to=application_cv_path, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Pending')
    applied_at = models.DateTimeField(auto_now_add=True)
    status_updated_at = models.DateTimeField(null=True, blank=True)
    # The student hid this application from their own list (it is not deleted)
    archived_by_student = models.BooleanField(default=False)

    # Interview slot, set by the company before deciding (status "Interview")
    interview_at = models.DateTimeField(null=True, blank=True)
    interview_mode = models.CharField(max_length=20, choices=INTERVIEW_MODES, blank=True)
    interview_location = models.CharField(
        max_length=255, blank=True, help_text="Address, meeting link or phone number.")
    interview_notes = models.TextField(blank=True)

    # Coordinator's placement decision (only meaningful once status is "Accepted")
    placement_status = models.CharField(
        max_length=20, choices=PLACEMENT_STATUS_CHOICES, default=PLACEMENT_PENDING)
    placement_note = models.TextField(blank=True, help_text="Rejection reason or approval note.")
    placement_decided_at = models.DateTimeField(null=True, blank=True)
    # Set when the coordinator completes the placement
    final_result = models.CharField(max_length=10, choices=FINAL_RESULT_CHOICES, blank=True)
    final_comment = models.TextField(blank=True)

    def __str__(self):
        return f"{self.student} - {self.listing.title}"

    @property
    def is_placement(self):
        """An Accepted application is a placement (official once the coordinator approves it)."""
        return self.status == 'Accepted'

    @property
    def placement_decided(self):
        return self.is_placement and self.placement_status in self.PLACEMENT_DECIDED

    @property
    def placement_label(self):
        """How the placement reads to people: shown next to an Accepted application."""
        if not self.is_placement:
            return ""
        return {
            self.PLACEMENT_PENDING: "Awaiting coordinator approval",
            self.PLACEMENT_APPROVED: "Placement approved",
            self.PLACEMENT_REJECTED: "Placement rejected",
            self.PLACEMENT_COMPLETED: "Placement completed",
        }[self.placement_status]

    @property
    def evaluation_or_none(self):
        """The company's evaluation of this placement, or None if there isn't one yet."""
        try:
            return self.evaluation
        except ObjectDoesNotExist:
            return None

    @property
    def has_interview(self):
        return self.interview_at is not None

    @property
    def cv_filename(self):
        return self.cv.name.rsplit("/", 1)[-1] if self.cv else ""

    def clear_interview(self):
        self.interview_at = None
        self.interview_mode = ""
        self.interview_location = ""
        self.interview_notes = ""


class InternshipReapplication(models.Model):
    """The single retry used by a student for a listing, retained if an application is deleted."""

    application = models.OneToOneField(
        InternshipApplication, on_delete=models.SET_NULL, null=True, related_name="reapplication")

    listing = models.ForeignKey("dashboards.Internship", on_delete=models.CASCADE)
    student = models.ForeignKey("profiles.StudentProfile", on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "listing"], name="unique_internship_reapplication"),
        ]


RATING = [MinValueValidator(1), MaxValueValidator(5)]


class Evaluation(models.Model):
    """The company's evaluation of an intern on an approved placement.
    One per placement; it can't be edited or deleted after it is submitted."""

    RATING_FIELDS = ("technical_skills", "communication", "punctuality", "teamwork")

    application = models.OneToOneField(
        InternshipApplication, on_delete=models.CASCADE, related_name="evaluation")
    technical_skills = models.PositiveSmallIntegerField(validators=RATING)
    communication = models.PositiveSmallIntegerField(validators=RATING)
    punctuality = models.PositiveSmallIntegerField(validators=RATING)
    teamwork = models.PositiveSmallIntegerField(validators=RATING)
    comments = models.TextField()
    would_hire = models.BooleanField("Would you hire this student?")
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"Evaluation of {self.application}"

    @property
    def ratings(self):
        """[(label, value), ...] for templates."""
        return [(self._meta.get_field(name).verbose_name.capitalize(), getattr(self, name))
                for name in self.RATING_FIELDS]

    @property
    def average(self):
        return round(sum(getattr(self, name) for name in self.RATING_FIELDS) / len(self.RATING_FIELDS), 1)
