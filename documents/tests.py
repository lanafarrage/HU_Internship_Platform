from accounts.factories import sample_pdf

import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from config.urls import development_media

from .models import Document, Placement

User = get_user_model()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class DocumentTests(APITestCase):
    def setUp(self):
        self.student = User.objects.create_user("student1", "student1@example.test", password="pass12345")
        self.other = User.objects.create_user("student2", "student2@example.test", password="pass12345")
        self.reviewer = User.objects.create_user(
            "coordinator", password="pass12345", is_staff=True
        )
        self.placement = Placement.objects.create(
            student=self.student, company_name="Acme", title="Intern"
        )
        self.other_placement = Placement.objects.create(
            student=self.other, company_name="Beta", title="Intern"
        )

    def pdf(self, name="cv.pdf"):
        return SimpleUploadedFile(name, sample_pdf(), content_type="application/pdf")

    def upload(self, placement):
        return self.client.post(
            "/api/documents/",
            {"placement": placement.id, "document_type": "offer_letter", "file": self.pdf()},
            format="multipart",
        )

    def test_student_can_upload(self):
        self.client.force_authenticate(self.student)
        r = self.upload(self.placement)
        self.assertEqual(r.status_code, 201)

    def test_linked_to_correct_student_and_placement(self):
        self.client.force_authenticate(self.student)
        r = self.upload(self.placement)
        doc = Document.objects.get(id=r.data["id"])
        self.assertEqual(doc.uploaded_by, self.student)
        self.assertEqual(doc.placement, self.placement)

    def test_cannot_upload_to_another_students_placement(self):
        self.client.force_authenticate(self.student)
        r = self.upload(self.other_placement)
        self.assertEqual(r.status_code, 400)

    def test_wrong_file_type_fails(self):
        self.client.force_authenticate(self.student)
        bad = SimpleUploadedFile("a.txt", b"hello", content_type="text/plain")
        r = self.client.post(
            "/api/documents/",
            {"placement": self.placement.id, "document_type": "other", "file": bad},
            format="multipart",
        )
        self.assertEqual(r.status_code, 400)

    def test_reviewer_can_see_all_students_cannot(self):
        self.client.force_authenticate(self.student)
        r = self.upload(self.placement)
        doc_id = r.data["id"]

        self.client.force_authenticate(self.reviewer)
        self.assertEqual(self.client.get(f"/api/documents/{doc_id}/").status_code, 200)

        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(f"/api/documents/{doc_id}/").status_code, 404)

    def test_download_links_and_content_require_document_access(self):
        self.client.force_authenticate(self.student)
        upload = self.upload(self.placement)
        pk = upload.data["id"]
        path = reverse("document-download", args=[pk])
        self.assertTrue(upload.data["file"].endswith(path))
        self.assertTrue(self.client.get(reverse("document-detail", args=[pk])).data["file"].endswith(path))
        self.assertTrue(self.client.get(reverse("document-list")).data[0]["file"].endswith(path))

        for user in (self.student, self.reviewer):
            self.client.force_authenticate(user)
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b"".join(response.streaming_content), sample_pdf())
            self.assertIn("attachment", response["Content-Disposition"])
            self.assertIn("no-store", response["Cache-Control"])
            response.close()

        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.client.force_authenticate(None)
        self.assertIn(self.client.get(path).status_code, (401, 403))

    def test_development_media_only_serves_public_asset_directories(self):
        from django.contrib.auth.models import AnonymousUser
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        from django.http import Http404
        from django.test import RequestFactory

        request = RequestFactory().get("/media/")
        request.user = AnonymousUser()
        public_name = default_storage.save("profile_pictures/test-image.png", ContentFile(b"public"))
        self.addCleanup(default_storage.delete, public_name)
        response = development_media(request, public_name)
        self.assertEqual(response.status_code, 200)
        response.close()

        for directory in ("documents", "student_cvs", "application_cvs"):
            with self.subTest(directory=directory), self.assertRaises(Http404):
                development_media(request, f"{directory}/file.pdf")
