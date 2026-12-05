from django.db import models


class InternshipApplication(models.Model):
    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Accepted', 'Accepted'),
        ('Rejected', 'Rejected'),
        ('Withdrawn', 'Withdrawn'),
    ]
    # The statuses a company representative may set (STH-45)
    COMPANY_STATUSES = ('Pending', 'Accepted', 'Rejected')

    listing = models.ForeignKey('dashboards.Internship', on_delete=models.CASCADE, related_name='applications')
    student = models.ForeignKey('profiles.StudentProfile', on_delete=models.CASCADE)
    cover_letter = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Pending')
    applied_at = models.DateTimeField(auto_now_add=True)
    status_updated_at = models.DateTimeField(null=True, blank=True)
    # The student hid this application from their own list (it is not deleted)
    archived_by_student = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.student} - {self.listing.title}"
