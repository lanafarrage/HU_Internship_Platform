from django.urls import path

from . import views

app_name = "placements"

urlpatterns = [
    path("", views.placement_list, name="list"),
    path("<int:pk>/", views.placement_detail, name="detail"),
    path("<int:pk>/decide/", views.placement_decide, name="decide"),
    path("<int:pk>/assign-supervisor/", views.placement_assign_supervisor, name="assign_supervisor"),
    path("<int:pk>/complete/", views.placement_complete, name="complete"),

    path("reports/", views.report_list, name="report_list"),
    path("<int:placement_pk>/reports/new/", views.report_create, name="report_create"),
    path("reports/<int:pk>/", views.report_detail, name="report_detail"),
    path("reports/<int:pk>/feedback/", views.report_feedback, name="report_feedback"),

    path("evaluations/", views.evaluation_list, name="evaluation_list"),
    path("<int:placement_pk>/evaluations/new/", views.evaluation_create, name="evaluation_create"),
    path("evaluations/<int:pk>/", views.evaluation_detail, name="evaluation_detail"),

    # Company: the university's "Evaluation of Intern" form, one per accepted applicant
    path("intern-evaluations/new/<int:application_pk>/", views.intern_report_create,
         name="intern_report_create"),
    path("intern-evaluations/<int:pk>/", views.intern_report_detail, name="intern_report_detail"),
]
