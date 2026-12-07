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
    ]
    # The statuses a company representative may set (STH-45).
    # "Interview" needs an interview slot (date and time) first.
    COMPANY_STATUSES = ('Pending', 'Interview', 'Accepted', 'Rejected')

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

    def __str__(self):
        return f"{self.student} - {self.listing.title}"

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
