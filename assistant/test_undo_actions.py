from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.factories import make_application, make_company, make_internship, make_student
from internships.models import InternshipApplication
from internships.services import archive_application, change_application_status, schedule_interview

from . import actions, student_ai, undo_actions
from .models import AIAction

Kind = AIAction.Kind


class UndoActionTests(TestCase):
    def setUp(self):
        self.student = make_student(skills=["Python"])
        self.company = make_company()
        self.listing = make_internship(self.company, "Backend internship", required_skills="Python")
        self.application = make_application(self.student, self.listing)

    def withdraw_all(self):
        with patch.object(student_ai, "complete_json") as model:
            action = student_ai.propose_application_action(self.student, "Withdraw from all my applications")
        model.assert_not_called()
        return actions.confirm(self.student, action.pk)

    def test_history_review_and_csrf_confirmation_restore_previous_statuses(self):
        second = make_application(self.student, make_internship(self.company, "Interview role"))
        scheduled_at = timezone.now() + timedelta(days=2)
        schedule_interview(self.company, second.pk, scheduled_at, "online", notes="Interview preparation")
        accepted = make_application(self.student, make_internship(self.company, "Accepted role"), status="Accepted")
        other = make_application(make_student(), self.listing)
        action = self.withdraw_all()
        self.assertCountEqual([row["id"] for row in action.undo_changes], [self.application.pk, second.pk])

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student)
        url = reverse("assistant:action_undo", args=[action.pk])
        self.assertContains(client.get(reverse("assistant:action_new")), url)
        review = client.get(url)
        self.assertContains(review, "Interview role")
        self.assertContains(review, "Confirm undo")
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Withdrawn")
        self.assertEqual(client.post(url).status_code, 403)

        token = client.cookies["csrftoken"].value
        self.assertRedirects(client.post(url, {"csrfmiddlewaretoken": token}),
                             reverse("assistant:action_detail", args=[action.pk]))
        self.application.refresh_from_db()
        second.refresh_from_db()
        accepted.refresh_from_db()
        other.refresh_from_db()
        action.refresh_from_db()
        self.assertEqual(self.application.status, "Pending")
        self.assertEqual(second.status, "Interview")
        self.assertEqual(second.interview_at, scheduled_at)
        self.assertEqual(accepted.status, "Accepted")
        self.assertEqual(other.status, "Pending")
        self.assertEqual(action.status, AIAction.Status.UNDONE)
        self.assertIsNotNone(action.undone_at)
        self.assertIn("Withdrew 2", action.result)
        with self.assertRaises(ValidationError):
            undo_actions.undo(self.student, action.pk)

    def test_other_user_cannot_preview_or_undo(self):
        action = self.withdraw_all()
        self.client.force_login(make_student())
        url = reverse("assistant:action_undo", args=[action.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Withdrawn")

    def test_changed_application_is_skipped_and_other_application_is_restored(self):
        second = make_application(self.student, make_internship(self.company, "Second internship"))
        action = self.withdraw_all()
        archive_application(self.student, self.application.pk)
        result = undo_actions.undo(self.student, action.pk)
        self.assertIn("Skipped 1", result.undo_result)
        self.application.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(self.application.archived_by_student)
        self.assertEqual(self.application.status, "Withdrawn")
        self.assertEqual(second.status, "Pending")

    def test_undo_cannot_override_a_coordinator_decision(self):
        action = actions.propose(self.company, Kind.ACCEPT_APPLICANTS, "Accept applicant", {
            "internship_id": self.listing.pk, "application_ids": [self.application.pk],
        })
        actions.confirm(self.company, action.pk)
        InternshipApplication.objects.filter(pk=self.application.pk).update(
            placement_status=InternshipApplication.PLACEMENT_APPROVED,
            placement_decided_at=timezone.now(),
        )
        with self.assertRaisesMessage(ValidationError, "changed or are no longer available"):
            undo_actions.undo(self.company, action.pk)
        action.refresh_from_db()
        self.application.refresh_from_db()
        self.assertEqual(action.status, AIAction.Status.EXECUTED)
        self.assertEqual(self.application.status, "Accepted")

    def test_undo_reset_restores_interview_and_undo_close_reopens_listing(self):
        slot = timezone.now() + timedelta(days=7)
        schedule_interview(self.company, self.application.pk, slot, "online", "Meeting link", "Interview notes")
        reset = actions.propose(self.company, Kind.RESET_APPLICANTS, "Reset applicant", {
            "internship_id": self.listing.pk, "application_ids": [self.application.pk],
        })
        actions.confirm(self.company, reset.pk)
        undo_actions.undo(self.company, reset.pk)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, "Interview")
        self.assertEqual(self.application.interview_at, slot)
        self.assertEqual(self.application.interview_notes, "Interview notes")

        close = actions.propose(self.company, Kind.CLOSE_LISTING, "Close internship", {"internship_id": self.listing.pk})
        actions.confirm(self.company, close.pk)
        undo_actions.undo(self.company, close.pk)
        self.listing.refresh_from_db()
        self.assertTrue(self.listing.is_open)

    def test_older_close_action_still_has_undo_after_adding_listing_removal(self):
        proposal = actions.propose(self.company, Kind.CLOSE_LISTING, "Close listing", {
            "internship_id": self.listing.pk,
        })
        confirmed = actions.confirm(self.company, proposal.pk)
        confirmed.undo_changes[0]["expected"].pop("removed_at")
        confirmed.save(update_fields=["undo_changes"])
        undo_actions.undo(self.company, proposal.pk)
        self.listing.refresh_from_db()
        self.assertTrue(self.listing.is_open)

    def test_undo_archive_makes_application_visible(self):
        change_application_status(self.company, self.application.pk, "Rejected")
        action = actions.propose(self.student, Kind.ARCHIVE_APPLICATIONS, "Archive", {
            "application_ids": [self.application.pk],
        })
        actions.confirm(self.student, action.pk)
        self.application.refresh_from_db()
        self.assertTrue(self.application.archived_by_student)
        undo_actions.undo(self.student, action.pk)
        self.application.refresh_from_db()
        self.assertFalse(self.application.archived_by_student)
        self.assertEqual(self.application.status, "Rejected")

    def test_undo_submission_withdraws_only_created_application_and_revokes_company_cv_access(self):
        target = make_internship(self.company, "Another internship", required_skills="Python")
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            self.student.profile.cv.save("resume.pdf", ContentFile(b"Saved CV"))
            action = student_ai.propose_application_action(self.student, "Apply to the top 1 internship that fit me")
            actions.confirm(self.student, action.pk)
            new_application = InternshipApplication.objects.get(student__user=self.student, listing=target)
            cv_url = reverse("application_cv", args=[new_application.pk])
            self.client.force_login(self.company)
            response = self.client.get(cv_url)
            self.assertEqual(response.status_code, 200)
            response.close()
            undo_actions.undo(self.student, action.pk)
            self.assertEqual(self.client.get(cv_url).status_code, 403)

        self.application.refresh_from_db()
        new_application.refresh_from_db()
        self.assertEqual(self.application.status, "Pending")
        self.assertEqual(new_application.status, "Withdrawn")

    def test_legacy_permanent_deletion_has_no_undo(self):
        legacy = AIAction.objects.create(
            user=self.company, kind=Kind.DELETE_APPLICANTS, instruction="Old action",
            status=AIAction.Status.EXECUTED, target_ids=[self.application.pk],
        )
        with self.assertRaises(ValidationError):
            undo_actions.undo(self.company, legacy.pk)
