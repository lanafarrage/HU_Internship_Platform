from django.contrib import admin
from .models import Evaluation, InternshipApplication


@admin.register(InternshipApplication)
class InternshipApplicationAdmin(admin.ModelAdmin):
    list_display = ("student", "listing", "status", "placement_status", "final_result", "applied_at")
    list_filter = ("status", "placement_status", "final_result")


@admin.register(Evaluation)
class EvaluationAdmin(admin.ModelAdmin):
    """Read-only: an evaluation can't be edited or deleted after it is submitted."""
    list_display = ("application", "technical_skills", "communication", "punctuality",
                    "teamwork", "would_hire", "submitted_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
