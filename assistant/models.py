from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class AIAction(models.Model):
    """A change the AI proposed from a natural-language request.

    Nothing is changed when the AI proposes it: the user sees a preview of the
    exact records affected and must confirm. The row is also the audit log.
    """

    EXPIRES_AFTER = timedelta(minutes=15)

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Waiting for confirmation"
        EXECUTED = "executed", "Done"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"
        FAILED = "failed", "Failed"

    class Kind(models.TextChoices):
        REJECT_APPLICANTS = "reject_applicants", "Reject applicants"
        CLOSE_LISTING = "close_listing", "Close (archive) internship listing"
        WITHDRAW_APPLICATIONS = "withdraw_applications", "Withdraw applications"
        ARCHIVE_APPLICATIONS = "archive_applications", "Archive applications"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_actions")
    kind = models.CharField(max_length=40, choices=Kind.choices)
    instruction = models.TextField()
    explanation = models.TextField(blank=True)       # the AI's reading of the request
    params = models.JSONField(default=dict, blank=True)
    target_ids = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PROPOSED)
    result = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} by {self.user} ({self.status})"

    @property
    def is_expired(self):
        return timezone.now() > self.created_at + self.EXPIRES_AFTER
