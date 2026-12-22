from django import forms
from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import Document, Placement

admin.site.register(Placement)


class DocumentAdminForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = "__all__"
        widgets = {"file": forms.FileInput}


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    form = DocumentAdminForm
    readonly_fields = ("download",)

    @admin.display(description="Current file")
    def download(self, document):
        if document and document.pk and document.file:
            url = reverse("document-download", args=[document.pk])
            return format_html('<a href="{}">Download document</a>', url)
        return "-"
