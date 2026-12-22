from django.contrib import admin
from .models import CompanyProfile, StudentProfile

admin.site.register(StudentProfile)


@admin.register(CompanyProfile)
class CompanyProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "location", "working_hours", "updated_at")
