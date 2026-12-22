"""AI features in the business-logic layer. The language model is always mocked."""
from datetime import timedelta
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.factories import make_application, make_company, make_internship, make_student
from internships.models import InternshipApplication

from . import actions, company_ai, student_ai
from .models import AIAction
from .services import AssistantError


def ai_returns(module, data):
    return mock.patch.object(module, "complete_json", return_value=data)


def ai_down(module):
    return mock.patch.object(module, "complete_json", side_effect=AssistantError("AI is down", 503))


class RankApplicantsTests(TestCase):
    def setUp(self):
        self.company = make_company()
        self.listing = make_internship(self.company, required_skills="Python, Django")
        self.strong = make_application(make_student(skills=["Python", "Django"], full_name="Strong Sam"), self.listing)
        self.weak = make_application(make_student(skills=["Excel"], full_name="Weak Will"), self.listing)
        make_application(make_student(full_name="Rejected Rita"), self.listing, status="Rejected")

    def test_ai_order_and_reasons_are_used(self):
        with ai_returns(company_ai, {"ranking": [
            {"ref": "C2", "fit_score": 80, "strengths": ["Analytical"], "gaps": [], "summary": "Good"},
            {"ref": "C1", "fit_score": 70, "strengths": ["Django"], "gaps": ["Testing"], "summary": "OK"},
            {"ref": "C99", "fit_score": 100},                      # invented ref: ignored
        ], "advice": "Interview both."}) as ai:
            result = company_ai.rank_applicants(self.company, self.listing.pk)
        names = [r["application"].student.full_name for r in result["rows"]]
        self.assertEqual(names, ["Weak Will", "Strong Sam"])
        self.assertTrue(result["ai_used"])
        self.assertEqual(result["rows"][1]["gaps"], ["Testing"])

        payload = ai.call_args.args[1]
        self.assertNotIn("Strong Sam", str(payload))             # names are not sent to the AI
        self.assertEqual(len(payload["candidates"]), 2)          # rejected applicants are left out

    def test_falls_back_to_skill_match_when_ai_is_down(self):
        with ai_down(company_ai):
            result = company_ai.rank_applicants(self.company, self.listing.pk)
        self.assertFalse(result["ai_used"])
        self.assertEqual(result["ai_error"], "AI is down")
        self.assertEqual(result["rows"][0]["application"], self.strong)
        self.assertEqual(result["rows"][0]["fit_score"], 100)

    def test_other_company_cannot_rank(self):
        with ai_returns(company_ai, {}) as ai:
            with self.assertRaises(PermissionDenied):
                company_ai.rank_applicants(make_company("other"), self.listing.pk)
        ai.assert_not_called()

    def test_page_shows_skill_order_without_calling_ai(self):
        self.client.force_login(self.company)
        with ai_returns(company_ai, {}) as ai:
            response = self.client.get(reverse("assistant:rank_applicants", args=[self.listing.public_id]))
        self.assertContains(response, "Strong Sam")
        ai.assert_not_called()


class CompanyActionTests(TestCase):
    def setUp(self):
        self.company = make_company("acme")
        self.listing = make_internship(self.company, "Front End Intern")
        self.apps = []
        for i in range(5):
            app = make_application(make_student(), self.listing)
            InternshipApplication.objects.filter(pk=app.pk).update(
                applied_at=timezone.now() - timedelta(days=5 - i))   # apps[4] is the latest
            self.apps.append(app)

    def propose(self, data, user=None, text="role is full, reject the 3 latest applicants"):
        with ai_returns(company_ai, data):
            return company_ai.propose_recruitment_action(user or self.company, text)

    def test_reject_latest_three_needs_confirmation(self):
        action = self.propose({"action": "reject_applicants", "internship_id": self.listing.pk, "count": 3})
        self.assertEqual(action.status, AIAction.Status.PROPOSED)
        self.assertEqual(sorted(action.target_ids), sorted(a.pk for a in self.apps[2:]))
        # nothing changed yet
        self.assertEqual(InternshipApplication.objects.filter(status="Pending").count(), 5)

        self.client.force_login(self.company)
        preview = self.client.get(reverse("assistant:action_detail", args=[action.pk]))
        self.assertContains(preview, "These 3 records will change")

        self.client.post(reverse("assistant:action_confirm", args=[action.pk]))
        statuses = [InternshipApplication.objects.get(pk=a.pk).status for a in self.apps]
        self.assertEqual(statuses, ["Pending", "Pending", "Rejected", "Rejected", "Rejected"])
        action.refresh_from_db()
        self.assertEqual(action.status, AIAction.Status.EXECUTED)

    def test_close_listing(self):
        action = self.propose({"action": "close_listing", "internship_id": self.listing.pk},
                              text="archive the front end listing, it's filled")
        actions.confirm(self.company, action.pk)
        self.listing.refresh_from_db()
        self.assertFalse(self.listing.is_open)

    def test_ai_cannot_target_another_companys_listing(self):
        other_listing = make_internship(make_company("beta"), "Beta role")
        make_application(make_student(), other_listing)
        with self.assertRaises(ValidationError):
            self.propose({"action": "reject_applicants", "internship_id": other_listing.pk, "count": 1})
        self.assertFalse(AIAction.objects.exists())

    def test_unsupported_request_changes_nothing(self):
        with self.assertRaises(ValidationError):
            self.propose({"action": "unsupported", "clarification": "I can't delete accounts."},
                         text="delete all students")

    def test_only_the_owner_can_confirm(self):
        action = self.propose({"action": "reject_applicants", "internship_id": self.listing.pk, "count": 1})
        with self.assertRaises(PermissionDenied):
            actions.confirm(make_company("intruder"), action.pk)
        self.assertEqual(InternshipApplication.objects.filter(status="Rejected").count(), 0)

    def test_expired_and_cancelled_proposals_do_nothing(self):
        action = self.propose({"action": "reject_applicants", "internship_id": self.listing.pk, "count": 2})
        AIAction.objects.filter(pk=action.pk).update(created_at=timezone.now() - timedelta(hours=1))
        with self.assertRaises(ValidationError):
            actions.confirm(self.company, action.pk)

        action = self.propose({"action": "reject_applicants", "internship_id": self.listing.pk, "count": 2})
        actions.cancel(self.company, action.pk)
        with self.assertRaises(ValidationError):
            actions.confirm(self.company, action.pk)
        self.assertEqual(InternshipApplication.objects.filter(status="Rejected").count(), 0)

    def test_records_changed_since_preview_are_skipped(self):
        action = self.propose({"action": "reject_applicants", "internship_id": self.listing.pk, "count": 2})
        InternshipApplication.objects.filter(pk=self.apps[4].pk).update(status="Accepted")
        result = actions.confirm(self.company, action.pk).result
        self.assertIn("Rejected 1 applicant", result)
        self.assertEqual(InternshipApplication.objects.get(pk=self.apps[4].pk).status, "Accepted")

    def test_students_cannot_use_company_actions(self):
        with self.assertRaises(PermissionDenied):
            self.propose({"action": "reject_applicants", "internship_id": self.listing.pk},
                         user=make_student())


@override_settings(MAPS_ENABLED=False)
class StudentAITests(TestCase):
    def setUp(self):
        self.company = make_company()
        self.student = make_student(skills=["Python"])
        self.a = make_internship(self.company, "Alpha", required_skills="Python, SQL")
        self.b = make_internship(self.company, "Beta", required_skills="Java")

    def test_fit_assessment(self):
        with ai_returns(student_ai, {"fit_level": "good", "summary": "Solid.", "strengths": ["Python"],
                                     "gaps": ["SQL"], "highlight": ["Projects"], "next_steps": []}):
            result = student_ai.assess_fit(self.student, self.a.pk)
        self.assertEqual(result["baseline"]["score"], 50)
        self.assertEqual(result["ai"]["gaps"], ["SQL"])

    def test_fit_page_works_when_ai_is_down(self):
        self.client.force_login(self.student)
        with ai_down(student_ai):
            response = self.client.post(reverse("assistant:student_fit", args=[self.a.public_id]))
        self.assertContains(response, "AI is down")
        self.assertContains(response, "50%")

    def test_cannot_assess_a_closed_listing_never_applied_to(self):
        closed = make_internship(self.company, "Closed", is_open=False)
        with self.assertRaises(PermissionDenied):
            student_ai.assess_fit(self.student, closed.pk)

    def test_compare_includes_commute_and_recommendation(self):
        with ai_returns(student_ai, {"comparison": [{"id": self.a.pk, "pros": ["Uses Python"], "cons": []}],
                                     "recommendation_id": self.a.pk, "recommendation": "Pick Alpha."}) as ai:
            result = student_ai.compare_internships(self.student, [self.a.pk, self.b.pk])
        self.assertEqual(result["recommendation_id"], self.a.pk)
        sent = ai.call_args.args[1]["internships"]
        self.assertIn("commute", sent[0])

    def test_student_ai_payload_excludes_private_profile_content_and_commute_address(self):
        from internships.commute import CommuteEstimate

        profile = self.student.profile
        profile.about_me = "Private bio text"
        profile.education = "Private education text"
        profile.experience = "Private experience text"
        profile.home_address = "Private home address"
        profile.cv = "student_cvs/PrivateFile.pdf"
        profile.save()
        estimate = CommuteEstimate("ok", message=profile.home_address, origin=profile.home_address,
                                   destination="Work address", distance_km=2, duration_min=10)
        with mock.patch.object(student_ai, "estimate_commute", return_value=estimate), \
                ai_returns(student_ai, {}) as model:
            student_ai.compare_internships(self.student, [self.a.pk, self.b.pk])
        payload = model.call_args.args[1]
        self.assertEqual(payload["internships"][0]["commute"], {
            "status": "ok", "distance_km": 2, "duration_min": 10,
        })
        for value in (profile.about_me, profile.education, profile.experience, profile.home_address,
                      profile.cv.name, self.student.email):
            self.assertNotIn(value, str(payload))

    def test_compare_needs_two_to_four(self):
        with self.assertRaises(ValidationError):
            student_ai.compare_internships(self.student, [self.a.pk])

    def test_compare_page_without_ai_on_get(self):
        self.client.force_login(self.student)
        with ai_returns(student_ai, {}) as ai:
            response = self.client.get(reverse("assistant:student_compare"), {"ids": [str(self.a.public_id), str(self.b.public_id)]})
        self.assertContains(response, "Alpha")
        ai.assert_not_called()

    def test_draft_fills_the_cover_letter_box(self):
        self.client.force_login(self.student)
        with ai_returns(student_ai, {"draft": "Dear Acme, I am keen to join."}):
            response = self.client.post(reverse("assistant:student_draft", args=[self.a.public_id]))
        self.assertContains(response, "Dear Acme, I am keen to join.")
        self.assertFalse(InternshipApplication.objects.exists())     # drafting never submits

    def test_withdraw_via_ai_only_touches_own_applications(self):
        mine = make_application(self.student, self.a)
        theirs = make_application(make_student(), self.a)
        with ai_returns(student_ai, {"action": "withdraw_applications",
                                     "application_ids": [mine.pk, theirs.pk]}):
            action = student_ai.propose_application_action(self.student, "withdraw from Alpha")
        self.assertEqual(action.target_ids, [mine.pk])
        actions.confirm(self.student, action.pk)
        self.assertEqual(InternshipApplication.objects.get(pk=mine.pk).status, "Withdrawn")
        self.assertEqual(InternshipApplication.objects.get(pk=theirs.pk).status, "Pending")


class NoAIForPlainLookupsTests(TestCase):
    """The professor's rule: browsing, searching and filtering never call the AI."""

    def test_browse_search_and_lists_use_the_orm_only(self):
        company = make_company()
        student = make_student(skills=["Python"])
        make_application(student, make_internship(company, "Python role"))
        boom = AssistantError("AI must not be called", 500)
        with mock.patch.object(company_ai, "complete_json", side_effect=boom), \
             mock.patch.object(student_ai, "complete_json", side_effect=boom), \
             override_settings(MAPS_ENABLED=False):
            self.client.force_login(student)
            for url in (reverse("browse_internships") + "?q=Python", reverse("recommended_internships"),
                        reverse("my_applications"), reverse("dashboards:student")):
                self.assertEqual(self.client.get(url).status_code, 200, url)
            self.client.force_login(company)
            for url in (reverse("company_applications") + "?status=Pending", reverse("dashboards:company")):
                self.assertEqual(self.client.get(url).status_code, 200, url)


class CvTextTests(TestCase):
    def test_docx_text_is_extracted(self):
        import io
        import zipfile

        from django.core.files.uploadedfile import SimpleUploadedFile

        from .cv_text import extract_cv_text

        body = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Built a Django REST API</w:t></w:r></w:p>"
                "<w:p><w:r><w:t>Python, SQL</w:t></w:r></w:p></w:body></w:document>")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", body)
        student = make_student()
        student.profile.cv = SimpleUploadedFile("cv.docx", buffer.getvalue())
        with self.settings(MEDIA_ROOT=self._media()):
            student.profile.save()
            self.assertEqual(extract_cv_text(student.profile.cv), "Built a Django REST API\nPython, SQL")

    def test_broken_file_gives_empty_text(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .cv_text import extract_cv_text

        student = make_student()
        student.profile.cv = SimpleUploadedFile("cv.pdf", b"not a real pdf")
        with self.settings(MEDIA_ROOT=self._media()):
            student.profile.save()
            self.assertEqual(extract_cv_text(student.profile.cv), "")

    def _media(self):
        import shutil
        import tempfile
        path = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path



class AgentWorkflowTests(TestCase):
    def setUp(self):
        self.company = make_company()
        self.listing = make_internship(self.company, "Data Analyst")

    def test_reject_remaining_leaves_accepted_and_new_applicants_alone(self):
        accepted = make_application(make_student(), self.listing, status="Accepted")
        interviewing = make_application(make_student(), self.listing, status="Interview")
        with ai_returns(company_ai, {"action": "reject_applicants", "internship_id": self.listing.pk}):
            action = company_ai.propose_recruitment_action(
                self.company, "Reject all remaining applicants for Data Analyst")
        new = make_application(make_student(), self.listing)
        actions.confirm(self.company, action.pk)
        for application, status in [(accepted, "Accepted"), (interviewing, "Rejected"), (new, "Pending")]:
            application.refresh_from_db()
            self.assertEqual(application.status, status)

    def test_delete_named_application_uses_anonymous_request_and_confirmed_targets(self):
        selected = make_application(make_student(full_name="Sam Example"), self.listing)
        retained = make_application(make_student(full_name="Taylor Example"), self.listing)
        with ai_returns(company_ai, {"action": "delete_applicants", "internship_id": self.listing.pk}) as ai:
            action = company_ai.propose_recruitment_action(
                self.company, "Delete the application from Sam Example for Data Analyst")
        self.assertNotIn("Sam Example", ai.call_args.args[1]["request"])
        self.assertEqual(action.target_ids, [selected.pk])
        self.assertTrue(InternshipApplication.objects.filter(pk=selected.pk).exists())
        actions.confirm(self.company, action.pk)
        selected.refresh_from_db()
        self.assertEqual(selected.status, "Removed")
        self.assertTrue(InternshipApplication.objects.filter(pk=retained.pk).exists())

    def test_listing_delete_rechecks_cascade_before_confirming(self):
        with ai_returns(company_ai, {"action": "delete_listing", "internship_id": self.listing.pk}):
            action = company_ai.propose_recruitment_action(self.company, "Delete the Data Analyst internship")
        make_application(make_student(), self.listing)
        with self.assertRaises(ValidationError):
            actions.confirm(self.company, action.pk)
        self.assertTrue(self.listing.__class__.objects.filter(pk=self.listing.pk).exists())

    def test_reopen_only_accepts_post_from_the_listing_owner(self):
        self.listing.is_open = False
        self.listing.save(update_fields=["is_open"])
        url = reverse("dashboards:internship_reopen", args=[self.listing.public_id])
        self.client.force_login(make_company())
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.company)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse("dashboards:company"))
        self.listing.refresh_from_db()
        self.assertTrue(self.listing.is_open)

    def test_agent_dashboard_link_and_proposal_submit_with_profile_cv(self):
        from tempfile import TemporaryDirectory
        from django.core.files.base import ContentFile

        student = make_student(skills=["Python"])
        more = [make_internship(self.company, title, required_skills="Python") for title in ("First", "Second")]
        make_internship(self.company, "Unavailable", required_skills="Python", is_open=False)
        self.client.force_login(student)
        for route in ("dashboards:student", "browse_internships", "recommended_internships", "student_profile"):
            page = self.client.get(reverse(route))
            self.assertContains(page, 'data-portal-back')
            self.assertContains(page, reverse("assistant:action_new"))
            self.assertContains(page, reverse("student_profile"))
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            student.profile.cv.save("resume.pdf", ContentFile(b"saved resume"))
            proposal = self.client.post(reverse("assistant:action_new"), {
                "instruction": "Apply to the top 3 internships that fit me"})
            action = AIAction.objects.get(user=student)
            self.assertRedirects(proposal, reverse("assistant:action_detail", args=[action.pk]))
            self.assertFalse(InternshipApplication.objects.filter(student__user=student).exists())
            self.client.post(reverse("assistant:action_confirm", args=[action.pk]))
            self.client.post(reverse("assistant:action_confirm", args=[action.pk]))
            applications = list(InternshipApplication.objects.filter(student__user=student))
            self.assertEqual({item.listing_id for item in applications}, {self.listing.pk, *(item.pk for item in more)})
            for application in applications:
                with application.cv.open("rb") as attached:
                    self.assertEqual(attached.read(), b"saved resume")

    @override_settings(MAPS_ENABLED=True)
    def test_nearest_agent_ranks_known_workplaces_by_distance(self):
        student = make_student(home_address="Home", cv="student_cvs/resume.pdf")
        near = make_internship(self.company, "Nearby", location="Near")
        make_internship(self.company, "Remote", location="Remote")
        coordinates = {"Home": (33.9, 35.5), "Near": (33.91, 35.5), "Beirut": (33.85, 35.5)}
        with mock.patch.object(actions, "geocode", side_effect=coordinates.get):
            proposal = student_ai.propose_application_action(student, "Apply to the 2 internships closest to me")
        self.assertEqual(proposal.target_ids, [near.pk, self.listing.pk])
        self.assertTrue(all("straight-line distance" in row["detail"] for row in actions.preview_rows(proposal)))
