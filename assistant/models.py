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
        UNDONE = "undone", "Undone"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"
        FAILED = "failed", "Failed"

    class Kind(models.TextChoices):
        REJECT_APPLICANTS = "reject_applicants", "Reject applicants"
        DECIDE_APPLICANTS = "decide_applicants", "Decide on applicants"
        APPROVE_PLACEMENTS = "approve_placements", "Approve placements"
        ACCEPT_APPLICANTS = "accept_applicants", "Accept applicants"
        RESET_APPLICANTS = "reset_applicants", "Move applicants to pending"
        DELETE_APPLICANTS = "delete_applicants", "Delete applications"
        DELETE_LISTING = "delete_listing", "Delete internship listing"
        APPLY_MATCHING = "apply_matching", "Apply to matching internships"
        APPLY_BEST = "apply_best", "Apply to best-fit internships"
        APPLY_NEAREST = "apply_nearest", "Apply to nearest internships"
        REOPEN_LISTING = "reopen_listing", "Reopen internship listing"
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
    undo_changes = models.JSONField(default=list, blank=True, editable=False)
    undo_result = models.TextField(blank=True, editable=False)
    undone_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} by {self.user} ({self.status})"

    @property
    def can_undo(self):
        return self.status == self.Status.EXECUTED and bool(self.undo_changes)

    @property
    def is_expired(self):
        return timezone.now() > self.created_at + self.EXPIRES_AFTER
