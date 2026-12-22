import json
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.factories import make_application, make_company, make_internship, make_student
from internships.models import InternshipApplication

from . import actions, company_ai, student_ai, undo_actions
from .models import AIAction


class BulkAgentTests(TestCase):
    def setUp(self):
        self.company = make_company()

    def test_apply_to_all_data_science_proposes_only_eligible_matches_and_can_undo(self):
        student = make_student()
        self.client.force_login(student)
        matching = [
            make_internship(self.company, title, category="Data Science")
            for title in ("Analytics", "Statistics")
        ]
        make_internship(self.company, "Other category", category="Cybersecurity")
        make_internship(self.company, "Expired", category="Data Science",
                        deadline=timezone.localdate() - timedelta(days=1))
        make_internship(self.company, "Closed", category="Data Science", is_open=False)
        existing_listing = make_internship(self.company, "Already applied", category="Data Science")
        existing = make_application(student, existing_listing)

        with TemporaryDirectory() as storage, self.settings(MEDIA_ROOT=storage):
            student.profile.cv.save("resume.pdf", ContentFile(b"Saved profile CV"))
            with patch.object(student_ai, "complete_json") as model:
                response = self.client.post(reverse("assistant:action_new"), {
                    "instruction": "apply to all data science internships found",
                })
            model.assert_not_called()
            proposal = AIAction.objects.get(user=student)
            detail = reverse("assistant:action_detail", args=[proposal.pk])
            self.assertRedirects(response, detail)
            self.assertCountEqual(proposal.target_ids, [item.pk for item in matching])
            self.assertEqual(InternshipApplication.objects.filter(student__user=student).count(), 1)
            self.assertContains(self.client.get(detail), "Your saved CV")

            late = make_internship(self.company, "New matching listing", category="Data Science")
            self.client.post(reverse("assistant:action_confirm", args=[proposal.pk]))
            submitted = InternshipApplication.objects.filter(student__user=student, listing__in=matching)
            self.assertEqual(submitted.count(), 2)
            self.assertFalse(InternshipApplication.objects.filter(student__user=student, listing=late).exists())
            self.assertFalse(submitted.filter(cv="").exists())
            undo_url = reverse("assistant:action_undo", args=[proposal.pk])
            self.assertContains(self.client.get(detail), "Undo")
            self.assertContains(self.client.get(undo_url), "Confirm undo")
            self.client.post(undo_url)
            self.assertEqual(submitted.filter(status="Withdrawn").count(), 2)
            existing.refresh_from_db()
            self.assertEqual(existing.status, "Pending")

    def test_delete_last_five_across_owned_listings_reviews_and_restores_only_those_five(self):
        listings = [make_internship(self.company, f"Internship {index}") for index in range(2)]
        records = [make_application(make_student(), listings[index % 2]) for index in range(6)]
        protected = make_application(make_student(), listings[0], status="Accepted")
        unrelated = make_application(make_student(), make_internship(make_company(), "Other company"))
        self.client.force_login(self.company)

        with patch.object(company_ai, "complete_json") as model:
            response = self.client.post(reverse("assistant:action_new"), {
                "instruction": "delete the last 5 applicants",
            })
        model.assert_not_called()
        proposal = AIAction.objects.get(user=self.company)
        detail = reverse("assistant:action_detail", args=[proposal.pk])
        self.assertRedirects(response, detail)
        self.assertEqual(proposal.target_ids, [app.pk for app in reversed(records[1:])])
        self.assertContains(self.client.get(detail), "These 5 records will change")
        self.assertFalse(InternshipApplication.objects.filter(status="Removed").exists())
        self.client.post(reverse("assistant:action_confirm", args=[proposal.pk]))
        removed = InternshipApplication.objects.filter(status="Removed")
        self.assertCountEqual(removed.values_list("pk", flat=True), proposal.target_ids)
        self.assertContains(self.client.get(detail), "Undo")

        # A different company cannot see or undo another company's proposal.
        self.client.force_login(unrelated.listing.company)
        undo_url = reverse("assistant:action_undo", args=[proposal.pk])
        self.assertEqual(self.client.get(undo_url).status_code, 403)
        self.assertEqual(self.client.post(undo_url).status_code, 403)
        self.client.force_login(self.company)
        self.client.post(undo_url)
        self.assertFalse(removed.exists())
        for record, status in [(records[0], "Pending"), (protected, "Accepted"), (unrelated, "Pending")]:
            record.refresh_from_db()
            self.assertEqual(record.status, status)

    def test_listing_removal_is_reversible_and_keeps_application_history(self):
        listing = make_internship(self.company, "Listing to remove")
        applicant = make_application(make_student(), listing)
        proposal = actions.propose(self.company, AIAction.Kind.DELETE_LISTING, "Delete listing",
                                   {"internship_id": listing.pk})
        actions.confirm(self.company, proposal.pk)
        listing.refresh_from_db()
        self.assertFalse(listing.is_open)
        self.assertIsNotNone(listing.removed_at)
        self.assertTrue(InternshipApplication.objects.filter(pk=applicant.pk).exists())
        self.client.force_login(self.company)
        self.assertNotContains(self.client.get(reverse("dashboards:company")), listing.title)
        undo_actions.undo(self.company, proposal.pk)
        listing.refresh_from_db()
        self.assertTrue(listing.is_open)
        self.assertIsNone(listing.removed_at)

    def test_chat_action_links_to_review_without_removing_applicants(self):
        listing = make_internship(self.company)
        applicant = make_application(make_student(), listing)
        self.client.force_login(self.company)
        result = self.client.post(reverse("assistant:ask"), json.dumps({
            "message": "Delete the last 1 applicant",
        }), content_type="application/json")
        self.assertEqual(result.status_code, 200)
        proposal = AIAction.objects.get(user=self.company)
        self.assertEqual(result.json()["action_url"], reverse("assistant:action_detail", args=[proposal.pk]))
        self.assertEqual(proposal.target_ids, [applicant.pk])
        self.assertEqual(proposal.status, AIAction.Status.PROPOSED)
        applicant.refresh_from_db()
        self.assertEqual(applicant.status, "Pending")



class BulkCompanyListingTests(TestCase):
    def setUp(self):
        self.company = make_company()
        self.first = make_internship(self.company, "Backend Python Intern")
        self.second = make_internship(self.company, "Back-end API Intern")
        self.unmatched = make_internship(self.company, "Frontend Intern")
        self.other = make_internship(make_company(), "Backend Intern")
        self.client.force_login(self.company)

    def _propose(self, instruction):
        with patch.object(company_ai, "complete_json") as model:
            response = self.client.post(reverse("assistant:action_new"), {"instruction": instruction})
        model.assert_not_called()
        proposal = AIAction.objects.get(user=self.company)
        self.assertRedirects(response, reverse("assistant:action_detail", args=[proposal.pk]))
        self.assertCountEqual(proposal.target_ids, [self.first.pk, self.second.pk])
        return proposal

    def test_lock_matching_listings_only_after_confirmation_and_allow_undo(self):
        proposal = self._propose("Lock all backend internships for me")
        self.assertEqual(proposal.kind, AIAction.Kind.CLOSE_LISTING)
        self.assertTrue(self.first.__class__.objects.filter(pk=self.first.pk, is_open=True).exists())
        late = make_internship(self.company, "Backend Test Intern")
        self.client.post(reverse("assistant:action_confirm", args=[proposal.pk]))
        for listing, expected in [(self.first, False), (self.second, False),
                                  (self.other, True), (self.unmatched, True), (late, True)]:
            listing.refresh_from_db()
            self.assertEqual(listing.is_open, expected)
        self.client.post(reverse("assistant:action_undo", args=[proposal.pk]))
        for listing in (self.first, self.second):
            listing.refresh_from_db()
            self.assertTrue(listing.is_open)

    def test_remove_matching_listings_and_undo_without_touching_protected_placements(self):
        protected = make_internship(self.company, "Backend Placement Intern")
        make_application(make_student(), protected, status="Accepted")
        self.client.force_login(self.company)
        proposal = self._propose("Delete all of my backend internship listings")
        self.assertEqual(proposal.kind, AIAction.Kind.DELETE_LISTING)
        self.client.post(reverse("assistant:action_confirm", args=[proposal.pk]))
        for listing in (self.first, self.second):
            listing.refresh_from_db()
            self.assertIsNotNone(listing.removed_at)
        for listing in (self.other, self.unmatched, protected):
            listing.refresh_from_db()
            self.assertIsNone(listing.removed_at)
        self.client.post(reverse("assistant:action_undo", args=[proposal.pk]))
        for listing in (self.first, self.second):
            listing.refresh_from_db()
            self.assertIsNone(listing.removed_at)



class RankedCompanyDecisionTests(TestCase):
    def setUp(self):
        self.company = make_company()
        self.listing = make_internship(self.company, "Backend Intern", required_skills="Python, SQL")
        self.ranked = [
            make_application(make_student(skills=skills), self.listing)
            for skills in (["Python", "SQL"], ["SQL"], ["Python"], ["Excel"])
        ]
        self.accepted = make_application(make_student(), self.listing, status="Accepted")
        self.unrelated = make_application(make_student(skills=["Python", "SQL"]),
                                          make_internship(make_company(), "Other Backend"))
        self.client.force_login(self.company)

    def test_confirm_and_undo_ranked_accept_and_reject_plan(self):
        with patch.object(company_ai, "complete_json") as model:
            response = self.client.post(reverse("assistant:action_new"), {
                "instruction": "accept my top 3 applicants and reject the others",
            })
        model.assert_not_called()
        proposal = AIAction.objects.get(user=self.company)
        detail = reverse("assistant:action_detail", args=[proposal.pk])
        self.assertRedirects(response, detail)
        preview = self.client.get(detail)
        self.assertContains(preview, "100% skill match")
        self.assertContains(preview, "pill pill-Rejected")
        self.assertCountEqual(proposal.target_ids, [record.pk for record in self.ranked])
        self.assertTrue(all(InternshipApplication.objects.get(pk=r.pk).status == "Pending" for r in self.ranked))
        later = make_application(make_student(skills=["Python", "SQL"]), self.listing)
        self.client.post(reverse("assistant:action_confirm", args=[proposal.pk]))
        for record, status in zip(self.ranked + [self.accepted, self.unrelated, later],
                                  ["Accepted", "Accepted", "Accepted", "Rejected", "Accepted", "Pending", "Pending"]):
            record.refresh_from_db()
            self.assertEqual(record.status, status)
        self.assertContains(self.client.get(detail), "Undo")
        self.client.post(reverse("assistant:action_undo", args=[proposal.pk]))
        self.assertTrue(all(InternshipApplication.objects.get(pk=r.pk).status == "Pending" for r in self.ranked))

    def test_changed_top_application_prevents_using_the_stale_plan(self):
        from django.core.exceptions import ValidationError
        from internships.services import change_application_status

        proposal = company_ai.propose_recruitment_action(
            self.company, "Accept the top two for Backend Intern and reject the rest")
        change_application_status(self.company, self.ranked[0].pk, "Rejected")
        self.assertEqual(actions.preview_rows(proposal), [])
        with self.assertRaisesMessage(ValidationError, "Applicants changed"):
            actions.confirm(self.company, proposal.pk)
        self.assertFalse(InternshipApplication.objects.filter(
            pk__in=[r.pk for r in self.ranked[1:]], status__in=["Accepted", "Rejected"]).exists())

    def test_latest_acceptance_with_listing_keeps_the_others_pending(self):
        other_listing = make_internship(self.company, "Front End Intern")
        make_application(make_student(), other_listing)
        proposal = company_ai.propose_recruitment_action(
            self.company, "Accept my last 1 applicant for Backend Intern")
        self.assertEqual(proposal.target_ids, [self.ranked[-1].pk])
        actions.confirm(self.company, proposal.pk)
        self.ranked[-1].refresh_from_db()
        self.assertEqual(self.ranked[-1].status, "Accepted")
