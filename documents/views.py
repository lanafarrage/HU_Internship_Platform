from django.http import FileResponse, Http404
from django.utils.cache import add_never_cache_headers
from rest_framework.generics import GenericAPIView, ListCreateAPIView, RetrieveAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated

from .models import Document
from .serializers import DocumentSerializer


class DocumentAccess:
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        documents = Document.objects.select_related("placement")
        if self.request.user.is_staff:
            return documents
        return documents.filter(placement__student=self.request.user)


class DocumentListCreateView(DocumentAccess, ListCreateAPIView):
    serializer_class = DocumentSerializer
    parser_classes = [FormParser, MultiPartParser]

    def perform_create(self, serializer):
        file = serializer.validated_data["file"]
        serializer.save(uploaded_by=self.request.user, original_name=file.name)


class DocumentDetailView(DocumentAccess, RetrieveAPIView):
    serializer_class = DocumentSerializer


class DocumentDownloadView(DocumentAccess, GenericAPIView):
    def get(self, request, *args, **kwargs):
        document = self.get_object()
        if not document.file:
            raise Http404("Document file is unavailable.")
        try:
            handle = document.file.open("rb")
        except FileNotFoundError as exc:
            raise Http404("Document file is unavailable.") from exc
        response = FileResponse(
            handle,
            as_attachment=True,
            filename=document.original_name or document.file.name.rsplit("/", 1)[-1],
            content_type="application/pdf",
        )
        add_never_cache_headers(response)
        return response
