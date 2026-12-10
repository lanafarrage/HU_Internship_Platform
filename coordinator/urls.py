from django.urls import path

from . import views

app_name = "coordinator"

urlpatterns = [
    path("approvals/", views.queue, name="queue"),
    path("placements/", views.placement_list, name="placements"),
    path("placements/<int:pk>/", views.placement_detail, name="placement_detail"),
    path("placements/<int:pk>/approve/", views.approve, name="approve"),
    path("placements/<int:pk>/reject/", views.reject, name="reject"),
    path("placements/<int:pk>/complete/", views.complete, name="complete"),
    path("students/", views.student_list, name="students"),
    path("students/<int:pk>/", views.student_detail, name="student_detail"),
    path("students/<int:pk>/cv/", views.student_cv, name="student_cv"),
    path("evaluations/", views.evaluation_list, name="evaluations"),
    path("evaluations/<int:pk>/", views.evaluation_detail, name="evaluation_detail"),
    path("profile/", views.profile, name="profile"),
]
