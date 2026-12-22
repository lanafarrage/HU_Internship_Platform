from datetime import timedelta
from tempfile import TemporaryDirectory

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.factories import make_application, make_company, make_internship, make_student
from assistant import actions, student_ai, undo_actions
from internships import services
from internships.models import InternshipApplication, InternshipReapplication


class ReapplicationTests(TestCase):
    def setUp(self):
        media = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(MEDIA_ROOT=media, MAPS_ENABLED=False))
        self.company = make_company()
        self.listing = make_internship(self.company, required_skills="Python")
        self.student = make_student(skills=["Python"])
        self.student.profile.cv.save("resume.pdf", ContentFile(b"Saved CV"))
        self.original = make_application(self.student, self.listing, cover_letter="Initial application")
        self.apply_url = reverse("apply_internship", args=[self.listing.public_id])
        self.client.force_login(self.student)

    def test_withdrawn_application_can_be_resubmitted_once_from_the_portal(self):
        self.assertContains(self.client.get(reverse("browse_internships")), "Applied")
        self.client.post(reverse("withdraw_application", args=[self.original.pk]))
        for page in ("browse_internships", "my_applications", "recommended_internships"):
            self.assertContains(self.client.get(reverse(page)), "Reapply")
        self.assertContains(self.client.get(self.apply_url), "Submit reapplication")

        response = self.client.post(self.apply_url, {"cover_letter": "New application", "attempt": "reapply"})
        self.assertRedirects(response, reverse("my_applications"))
        self.original.refresh_from_db()
        retry = self.listing.applications.exclude(pk=self.original.pk).get()
        self.assertEqual(self.original.status, "Withdrawn")
        self.assertEqual(self.original.cover_letter, "Initial application")
        self.assertEqual(retry.status, "Pending")
        self.assertEqual(retry.cover_letter, "New application")
        self.assertTrue(retry.cv)
        self.assertContains(self.client.get(reverse("my_applications")), f"<strong>{self.listing.title}</strong>", count=2)

        self.client.post(reverse("withdraw_application", args=[retry.pk]))
        self.assertContains(self.client.get(reverse("browse_internships")), "Retry used")
        self.assertRedirects(self.client.post(self.apply_url, {"attempt": "reapply"}), reverse("my_applications"))
        self.assertEqual(self.listing.applications.count(), 2)

    def test_retry_is_still_used_after_company_deletes_second_application(self):
        services.withdraw_application(self.student, self.original.pk)
        retry = services.submit_application(self.student, self.listing.pk, reapply=True)
        deletion = actions.propose(self.company, "delete_applicants", "Delete application", {
            "internship_id": self.listing.pk, "application_ids": [retry.pk],
        })
        actions.confirm(self.company, deletion.pk)
        self.assertTrue(InternshipReapplication.objects.filter(student__user=self.student).exists())
        with self.assertRaisesMessage(ValidationError, "already used"):
            services.submit_application(self.student, self.listing.pk, reapply=True)

    def test_rejected_closed_and_expired_applications_do_not_offer_retry(self):
        services.change_application_status(self.company, self.original.pk, "Rejected")
        self.assertNotContains(self.client.get(reverse("my_applications")), "Reapply")
        with self.assertRaisesMessage(ValidationError, "already applied"):
            services.submit_application(self.student, self.listing.pk, reapply=True)
        expired = make_internship(self.company, deadline=timezone.localdate() - timedelta(days=1))
        closed = make_internship(self.company, is_open=False)
        for listing in (expired, closed):
            make_application(self.student, listing, status="Withdrawn")
            with self.assertRaisesMessage(ValidationError, "no longer accepting"):
                services.submit_application(self.student, listing.pk, reapply=True)
        self.assertNotContains(self.client.get(reverse("my_applications")), "Reapply")

    def test_stale_first_application_form_does_not_spend_retry(self):
        services.withdraw_application(self.student, self.original.pk)
        response = self.client.post(self.apply_url, {"attempt": "first"})
        self.assertContains(response, "Your application history changed")
        self.assertFalse(InternshipReapplication.objects.exists())
        self.assertEqual(self.listing.applications.count(), 1)

    def test_ai_reapplication_prevents_undo_from_reactivating_original(self):
        withdrawal = student_ai.propose_application_action(self.student, "Withdraw all my applications")
        withdrawal = actions.confirm(self.student, withdrawal.pk)
        retry = student_ai.propose_application_action(self.student, "Apply to the top 1 internship that fit me")
        self.assertIn("one reapplication", actions.preview_rows(retry)[0]["detail"])
        actions.confirm(self.student, retry.pk)

        self.assertEqual(undo_actions.preview(withdrawal), [])
        with self.assertRaises(ValidationError):
            undo_actions.undo(self.student, withdrawal.pk)
        self.assertEqual(self.listing.applications.filter(student__user=self.student, status="Pending").count(), 1)
        self.original.refresh_from_db()
        self.assertEqual(self.original.status, "Withdrawn")

    def test_ai_can_undo_withdrawal_of_the_retry_itself(self):
        services.withdraw_application(self.student, self.original.pk)
        retry = services.submit_application(self.student, self.listing.pk, reapply=True)
        withdrawal = student_ai.propose_application_action(self.student, "Withdraw all my applications")
        actions.confirm(self.student, withdrawal.pk)
        undo_actions.undo(self.student, withdrawal.pk)
        retry.refresh_from_db()
        self.original.refresh_from_db()
        self.assertEqual(retry.status, "Pending")
        self.assertEqual(self.original.status, "Withdrawn")

    def test_retry_does_not_affect_other_students(self):
        other = make_student()
        make_application(other, self.listing, status="Withdrawn")
        self.assertNotContains(self.client.get(reverse("browse_internships")), "Reapply")
        self.assertFalse(InternshipApplication.objects.filter(student__user=other, status="Pending").exists())
