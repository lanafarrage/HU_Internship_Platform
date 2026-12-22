from django.urls import path
from .views import DocumentDetailView, DocumentDownloadView, DocumentListCreateView

urlpatterns = [
    path("documents/", DocumentListCreateView.as_view(), name="document-list"),
    path("documents/<int:pk>/download/", DocumentDownloadView.as_view(), name="document-download"),
    path("documents/<int:pk>/", DocumentDetailView.as_view(), name="document-detail"),
]