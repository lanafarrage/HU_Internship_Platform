"""Applying with a CV, skill alignment, applicant details, interviews (company review)."""
import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.factories import sample_pdf, make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from internships import services
from internships.models import InternshipApplication

TEMP_MEDIA = tempfile.mkdtemp()


def pdf(name="cv.pdf"):
    return SimpleUploadedFile(name, sample_pdf(), content_type="application/pdf")


def future_slot(days=3):
    return (timezone.localtime() + timedelta(days=days)).replace(second=0, microsecond=0)


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ApplyWithCVTests(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        self.company = make_company(company_name="Acme")
        self.listing = make_internship(self.company)
        self.student = make_student(skills=["Python"])

    def test_profile_cv_is_attached_automatically(self):
        profile = self.student.profile
        profile.cv.save("mine.pdf", pdf("mine.pdf"))
        self.client.force_login(self.student)
        r = self.client.post(reverse("apply_internship", args=[self.listing.public_id]), {"cover_letter": "Hi"})
        self.assertRedirects(r, reverse("my_applications"))
        application = InternshipApplication.objects.get()
        self.assertTrue(application.cv)
        self.assertNotEqual(application.cv.name, profile.cv.name)   # a copy, not the same file
        with application.cv.open("rb") as f:
            self.assertEqual(f.read(), sample_pdf())

    def test_cv_required_when_profile_has_none_and_upload_is_saved_to_profile(self):
        self.client.force_login(self.student)
        r = self.client.post(reverse("apply_internship", args=[self.listing.public_id]), {"cover_letter": "Hi"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Please upload your CV")
        self.assertFalse(InternshipApplication.objects.exists())

        r = self.client.post(reverse("apply_internship", args=[self.listing.public_id]),
                             {"cover_letter": "Hi", "cv": pdf()})
        self.assertRedirects(r, reverse("my_applications"))
        self.assertTrue(InternshipApplication.objects.get().cv)
        self.student.profile.refresh_from_db()
        self.assertTrue(self.student.profile.cv)

    def test_wrong_file_type_is_refused(self):
        self.client.force_login(self.student)
        bad = SimpleUploadedFile("cv.exe", b"MZ", content_type="application/octet-stream")
        r = self.client.post(reverse("apply_internship", args=[self.listing.public_id]), {"cv": bad})
        self.assertContains(r, "PDF or DOCX")
        self.assertFalse(InternshipApplication.objects.exists())

    def test_plain_text_named_pdf_is_rejected(self):
        self.client.force_login(self.student)
        file = SimpleUploadedFile("fake.pdf", b"Plain text", content_type="application/pdf")
        response = self.client.post(reverse("apply_internship", args=[self.listing.public_id]), {"cv": file})
        self.assertContains(response, "does not contain a valid PDF or DOCX")
        self.assertFalse(InternshipApplication.objects.exists())

    def test_only_owner_company_student_and_coordinator_can_open_the_cv(self):
        self.student.profile.cv.save("mine.pdf", pdf())
        application = make_application(self.student, self.listing)
        services.attach_cv(application, profile=self.student.profile)
        url = reverse("application_cv", args=[application.pk])

        coordinator = make_user(Roles.COORDINATOR)
        for user, status in [(self.company, 200), (self.student, 200), (coordinator, 200),
                             (make_company(company_name="Other"), 403), (make_student(), 403)]:
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertEqual(response.status_code, status, user.username)
            if status == 200:
                response.close()
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)


class ApplicantDetailsTests(TestCase):

    def setUp(self):
        self.company = make_company(company_name="Acme")
        self.listing = make_internship(self.company, required_skills="Python, Django, SQL, Docker")
        self.student = make_student(skills=["Python", "SQL"], major="Computer Science", year_of_study=3)
        self.application = make_application(self.student, self.listing)
        self.client.force_login(self.company)

    def test_skill_alignment(self):
        alignment = services.skill_alignment(self.student.profile, self.listing)
        self.assertEqual(alignment["score"], 50)
        self.assertEqual(alignment["missing"], ["Django", "Docker"])

    def test_applicants_table_shows_major_year_email_and_match(self):
        r = self.client.get(reverse("company_applications"))
        for text in ("Major", "Year of study", "Email", "Skill match",
                     "Computer Science", "Third year", self.student.email, "50%"):
            self.assertContains(r, text)

    def test_listing_page_shows_the_same_details(self):
        r = self.client.get(reverse("listing_applicants", args=[self.listing.public_id]))
        for text in ("Computer Science", "Third year", self.student.email, "50%"):
            self.assertContains(r, text)


class InterviewTests(TestCase):

    def setUp(self):
        self.company = make_company(company_name="Acme")
        self.listing = make_internship(self.company)
        self.student = make_student()
        self.application = make_application(self.student, self.listing)

    def schedule(self, user=None, **data):
        self.client.force_login(user or self.company)
        prefix = f"iv{self.application.pk}"
        payload = {f"{prefix}-interview_at": future_slot().strftime("%Y-%m-%dT%H:%M"),
                   f"{prefix}-interview_mode": "online",
                   f"{prefix}-interview_location": "https://meet.example/abc",
                   f"{prefix}-interview_notes": "Bring your portfolio"}
        payload.update({f"{prefix}-{k}": v for k, v in data.items()})
        return self.client.post(reverse("schedule_interview", args=[self.application.pk]), payload)

    def test_company_can_accept_immediately_without_interview(self):
        services.change_application_status(self.company, self.application.pk, "Accepted")
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Accepted")
        self.assertEqual(self.application.placement_status, InternshipApplication.PLACEMENT_PENDING)

    def test_schedule_interview_then_accept(self):
        self.schedule()
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Interview")
        self.assertEqual(self.application.interview_mode, "online")
        self.assertFalse(self.application.is_placement)

        services.change_application_status(self.company, self.application.pk, "Accepted")
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Accepted")
        self.assertIsNotNone(self.application.interview_at)   # kept as history

    def test_interview_slot_shows_under_applicant_name(self):
        self.schedule()
        r = self.client.get(reverse("company_applications"))
        self.assertContains(r, "ap-interview")
        self.assertContains(r, "https://meet.example/abc")

    def test_student_sees_interview_and_can_withdraw(self):
        self.schedule()
        self.client.force_login(self.student)
        r = self.client.get(reverse("my_applications"))
        self.assertContains(r, "Interview invitation")
        self.assertContains(r, "Bring your portfolio")
        services.withdraw_application(self.student, self.application.pk)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Withdrawn")

    def test_interview_needs_a_future_slot(self):
        past = (timezone.localtime() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        self.schedule(interview_at=past)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Pending")

    def test_online_interview_needs_a_link(self):
        self.schedule(interview_location="")
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Pending")

    def test_interview_status_without_slot_is_refused(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            services.change_application_status(self.company, self.application.pk, "Interview")

    def test_undo_cancels_the_interview(self):
        self.schedule()
        services.change_application_status(self.company, self.application.pk, "Pending")
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Pending")
        self.assertIsNone(self.application.interview_at)

    def test_other_company_cannot_schedule(self):
        other = make_company(company_name="Other")
        r = self.schedule(user=other)
        self.assertEqual(r.status_code, 404)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Pending")

    def test_cannot_interview_after_rejecting(self):
        from django.core.exceptions import ValidationError
        services.change_application_status(self.company, self.application.pk, "Rejected")
        with self.assertRaises(ValidationError):
            services.schedule_interview(self.company, self.application.pk, future_slot(), "phone")
