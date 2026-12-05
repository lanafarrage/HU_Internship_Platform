from django.urls import path
from . import ai_views, views

app_name = "assistant"

urlpatterns = [
    path("", views.chat_view, name="chat"),
    path("ask/", views.ask_view, name="ask"),
    path("clear/", views.clear_view, name="clear"),

    # AI business-logic features (Sprint 2)
    path("company/listings/<int:pk>/rank/", ai_views.rank_applicants, name="rank_applicants"),
    path("actions/new/", ai_views.action_new, name="action_new"),
    path("actions/<int:pk>/", ai_views.action_detail, name="action_detail"),
    path("actions/<int:pk>/confirm/", ai_views.action_confirm, name="action_confirm"),
    path("actions/<int:pk>/cancel/", ai_views.action_cancel, name="action_cancel"),
    path("student/fit/<int:pk>/", ai_views.student_fit, name="student_fit"),
    path("student/compare/", ai_views.student_compare, name="student_compare"),
    path("student/draft/<int:pk>/", ai_views.student_draft, name="student_draft"),
]
