from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework import serializers
from .models import StudentProfile, Skill, StudentSkill

from .upload_validation import MAX_CV_SIZE, validate_upload


class SkillSerializer(serializers.ModelSerializer):
    class Meta:
        model = Skill
        fields = ["id", "name"]


class StudentSkillSerializer(serializers.ModelSerializer):
    skill_name = serializers.CharField(source="skill.name", read_only=True)

    class Meta:
        model = StudentSkill
        fields = ["id", "skill", "skill_name", "level"]


class StudentProfileSerializer(serializers.ModelSerializer):
    student_skills = StudentSkillSerializer(many=True, read_only=True)

    class Meta:
        model = StudentProfile
        exclude = ["user"]
        read_only_fields = ["updated_at"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.cv:
            path = reverse("profile_cv")
            request = self.context.get("request")
            data["cv"] = request.build_absolute_uri(path) if request else path
        return data

    def validate_cv(self, file):
        try:
            return validate_upload(file, max_bytes=MAX_CV_SIZE, allow_docx=True)
        except ValidationError as error:
            raise serializers.ValidationError(error.messages) from error

    def update(self, instance, validated_data):
        old_name = instance.cv.name if instance.cv else None
        instance = super().update(instance, validated_data)
        new_name = instance.cv.name if instance.cv else None
        # delete the old file from disk once a new one has replaced it
        if "cv" in validated_data and old_name and old_name != new_name:
            instance.cv.storage.delete(old_name)
        return instance
