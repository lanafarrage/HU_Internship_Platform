from django.contrib import admin

from .models import Evaluation, InternEvaluationReport, ProgressReport


@admin.register(ProgressReport)
class ProgressReportAdmin(admin.ModelAdmin):
    list_display = ("title", "student", "placement", "status", "submitted_at")
    list_filter = ("status",)


@admin.register(Evaluation)
class EvaluationAdmin(admin.ModelAdmin):
    list_display = ("student", "evaluator", "evaluator_type", "kind", "overall_rating", "submitted_at")
    list_filter = ("evaluator_type", "kind")


@admin.register(InternEvaluationReport)
class InternEvaluationReportAdmin(admin.ModelAdmin):
    list_display = ("intern_name", "organization_name", "supervisor_name", "would_hire", "submitted_at")
    list_filter = ("would_hire",)
