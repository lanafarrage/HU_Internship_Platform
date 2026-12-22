from django.urls import path
from django.views.generic import RedirectView
from . import views

app_name = "dashboards"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="accounts:home")),
    path("student/", views.student_dashboard, name="student"),
    path("company/", views.company_dashboard, name="company"),
    path("company/profile/", views.company_profile_edit, name="company_profile"),
    path("coordinator/", views.coordinator_dashboard, name="coordinator"),
    path("supervisor/profile/", views.supervisor_profile, name="supervisor_profile"),
    path("supervisor/", views.supervisor_dashboard, name="supervisor"),
    path("internships/new/", views.internship_create, name="internship_create"),
    path("internships/<uuid:public_id>/edit/", views.internship_edit, name="internship_edit"),
    path("internships/<uuid:public_id>/reopen/", views.internship_reopen, name="internship_reopen"),
    path("internships/<uuid:public_id>/close/", views.internship_close, name="internship_close"),
    path("internships/<uuid:public_id>/delete/", views.internship_delete, name="internship_delete"),
]