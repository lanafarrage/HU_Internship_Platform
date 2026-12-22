from django.core.exceptions import ValidationError
from rest_framework import serializers
from rest_framework.reverse import reverse
from profiles.upload_validation import validate_upload

from .models import Document

MAX_DOCUMENT_SIZE = 10 * 1024 * 1024


class DocumentSerializer(serializers.ModelSerializer):
    file = serializers.FileField(use_url=False)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.file:
            data["file"] = reverse("document-download", kwargs={"pk": instance.pk},
                                   request=self.context.get("request"))
        return data

    class Meta :
        model = Document
        fields = [
            "id", "placement", "document_type", "file",
            "original_name", "uploaded_by", "uploaded_at",
        ]
        read_only_fields = ["uploaded_by", "uploaded_at", "original_name"]
    
    def validate_file(self, file):
        try:
            return validate_upload(file, max_bytes=MAX_DOCUMENT_SIZE)
        except ValidationError as error:
            raise serializers.ValidationError(error.messages) from error

    def validate_placement(self, placement):
        user = self.context["request"].user
        if placement.student != user:
            raise serializers.ValidationError("This is not your placements")
        
        return placement

