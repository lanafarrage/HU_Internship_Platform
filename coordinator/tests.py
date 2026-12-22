"""University coordinator: placement approval, completion, students, evaluations,
profile and access control (the coordinator specification's done checklist)."""
import json

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.factories import make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from assistant.tools import run_tool, tools_for_role
from internships import services as application_services
from internships.models import Evaluation, InternshipApplication

from . import selectors, services

App = InternshipApplication
EVALUATION = {"technical_skills": 4, "communication": 5, "punctuality": 3, "teamwork": 4,
              "comments": "Reliable and curious.", "would_hire": True}
EVALUATION_POST = {"technical_skills": "4", "communication": "5", "punctuality": "3", "teamwork": "4",
                   "comments": "Reliable and curious.", "would_hire": "yes"}


class PlacementFixture(TestCase):
    def setUp(self):
        self.coordinator = make_user(Roles.COORDINATOR, first_name="Nora")
        self.acme = make_company("acme", "Acme")
        self.beta = make_company("beta", "Beta")
        self.student = make_student("sara", skills=["Python"], full_name="Sara Ali")
        self.other_student = make_student("karim", full_name="Karim Nassar")
        self.listing = make_internship(self.acme, "Backend Intern")
        self.app = make_application(self.student, self.listing)

    def accept(self, application=None, company=None):
        application = application or self.app
        application_services.change_application_status(company or self.acme, application.pk, "Accepted")
        application.refresh_from_db()
        return application

    def approve(self, application=None):
        application = application or self.app
        services.approve_placement(self.coordinator, application.pk)
        application.refresh_from_db()
        return application

    def evaluate(self, application=None, company=None):
        application = application or self.app
        return application_services.submit_evaluation(company or self.acme, application.pk, EVALUATION)


@override_settings(MAPS_ENABLED=False)
class ApprovalTests(PlacementFixture):
    def test_accepted_application_appears_in_the_queue(self):
        self.client.force_login(self.coordinator)
        self.assertNotContains(self.client.get(reverse("coordinator:queue")), "Sara Ali")
        self.accept()
        response = self.client.get(reverse("coordinator:queue"))
        self.assertContains(response, "Sara Ali")
        self.assertContains(response, "Backend Intern")
        self.assertContains(response, "Acme")
        self.assertContains(response, "33%")       # Python out of Python, Django, SQL

    def test_approve_and_the_student_sees_approved(self):
        self.accept()
        self.client.force_login(self.coordinator)
        response = self.client.post(reverse("coordinator:approve", args=[self.app.pk]), {"note": "Good fit"})
        self.assertRedirects(response, reverse("coordinator:placement_detail", args=[self.app.pk]))
        self.app.refresh_from_db()
        self.assertEqual(self.app.placement_status, App.PLACEMENT_APPROVED)
        self.assertEqual(self.app.placement_note, "Good fit")
        self.assertIsNotNone(self.app.placement_decided_at)

        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("my_applications")), "Placement approved")

    def test_reject_without_reason_is_blocked(self):
        self.accept()
        self.client.force_login(self.coordinator)
        page = self.client.get(reverse("coordinator:queue"))
        self.assertContains(page, f'id="reason-{self.app.pk}" name="reason" rows="3" maxlength="2000" required')
        for reason in ("", "   "):
            self.client.post(reverse("coordinator:reject", args=[self.app.pk]), {"reason": reason})
            self.app.refresh_from_db()
            self.assertEqual(self.app.placement_status, App.PLACEMENT_PENDING)
        with self.assertRaises(ValidationError):
            services.reject_placement(self.coordinator, self.app.pk, "")

    def test_reject_with_reason_and_the_student_sees_the_reason(self):
        self.accept()
        self.client.force_login(self.coordinator)
        self.client.post(reverse("coordinator:reject", args=[self.app.pk]),
                         {"reason": "The internship is too short for credit."})
        self.app.refresh_from_db()
        self.assertEqual(self.app.placement_status, App.PLACEMENT_REJECTED)
        self.assertIsNotNone(self.app.placement_decided_at)

        self.client.force_login(self.student)
        response = self.client.get(reverse("my_applications"))
        self.assertContains(response, "Placement rejected")
        self.assertContains(response, "The internship is too short for credit.")

    def test_only_accepted_applications_can_be_decided(self):
        with self.assertRaises(ValidationError):
            services.approve_placement(self.coordinator, self.app.pk)     # still Pending
        self.client.force_login(self.coordinator)
        response = self.client.post(reverse("coordinator:approve", args=[self.app.pk]))
        self.assertEqual(response.status_code, 404)

    def test_a_decision_is_made_only_once(self):
        self.accept()
        self.approve()
        with self.assertRaises(ValidationError):
            services.reject_placement(self.coordinator, self.app.pk, "Changed my mind")
        with self.assertRaises(ValidationError):
            services.approve_placement(self.coordinator, self.app.pk)

    def test_company_cannot_change_the_status_after_a_decision(self):
        self.accept()
        self.approve()
        self.client.force_login(self.acme)
        self.client.post(reverse("update_application_status", args=[self.app.pk]), {"status": "Rejected"})
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "Accepted")
        page = self.client.get(reverse("listing_applicants", args=[self.listing.public_id]))
        self.assertNotContains(page, reverse("update_application_status", args=[self.app.pk]))
        self.assertContains(page, "Placement approved")

    def test_company_sees_awaiting_coordinator_approval(self):
        self.accept()
        self.client.force_login(self.acme)
        page = self.client.get(reverse("listing_applicants", args=[self.listing.public_id]))
        self.assertContains(page, "Awaiting coordinator approval")
        self.assertNotContains(page, reverse("evaluate_placement", args=[self.app.pk]))

    def test_warning_when_the_student_already_has_an_approved_placement(self):
        self.accept()
        self.approve()
        second = self.accept(make_application(self.student, make_internship(self.beta, "Data Intern")),
                             company=self.beta)
        self.client.force_login(self.coordinator)
        response = self.client.get(reverse("coordinator:queue"))
        self.assertContains(response, "Already has an approved placement at Acme")
        response = self.client.get(reverse("coordinator:placement_detail", args=[second.pk]))
        self.assertContains(response, "already has an approved placement")
        # A warning, not a block
        services.approve_placement(self.coordinator, second.pk)

    def test_placement_detail_shows_profile_cover_letter_and_listing(self):
        self.app.cover_letter = "I love APIs."
        self.app.save()
        self.accept()
        self.client.force_login(self.coordinator)
        response = self.client.get(reverse("coordinator:placement_detail", args=[self.app.pk]))
        for text in ("Sara Ali", "I love APIs.", "Build APIs", "Python, Django, SQL", "Python"):
            self.assertContains(response, text)

    def test_queue_is_oldest_first(self):
        second = make_application(self.other_student, self.listing)
        self.accept(second)
        self.accept()
        rows = list(selectors.pending_placements())
        self.assertEqual([a.pk for a in rows], [second.pk, self.app.pk])


@override_settings(MAPS_ENABLED=False)
class EvaluationAndCompletionTests(PlacementFixture):
    def test_company_can_evaluate_only_approved_placements(self):
        with self.assertRaises(ValidationError):
            self.evaluate()                       # not accepted
        self.accept()
        with self.assertRaises(ValidationError):
            self.evaluate()                       # not approved yet
        self.client.force_login(self.acme)
        response = self.client.get(reverse("evaluate_placement", args=[self.app.pk]))
        self.assertRedirects(response, reverse("listing_applicants", args=[self.listing.public_id]))

        self.approve()
        page = self.client.get(reverse("listing_applicants", args=[self.listing.public_id]))
        self.assertContains(page, reverse("evaluate_placement", args=[self.app.pk]))
        response = self.client.post(reverse("evaluate_placement", args=[self.app.pk]), EVALUATION_POST)
        self.assertRedirects(response, reverse("placement_evaluation", args=[self.app.pk]))
        evaluation = Evaluation.objects.get(application=self.app)
        self.assertEqual((evaluation.technical_skills, evaluation.punctuality, evaluation.would_hire), (4, 3, True))

    def test_company_can_evaluate_only_once(self):
        self.accept()
        self.approve()
        self.evaluate()
        with self.assertRaises(ValidationError):
            self.evaluate()
        self.client.force_login(self.acme)
        self.client.post(reverse("evaluate_placement", args=[self.app.pk]),
                         {**EVALUATION_POST, "comments": "Second try"})
        self.assertEqual(Evaluation.objects.filter(application=self.app).count(), 1)
        self.assertEqual(Evaluation.objects.get(application=self.app).comments, "Reliable and curious.")

    def test_company_cannot_evaluate_another_companys_intern(self):
        self.accept()
        self.approve()
        with self.assertRaises(Exception):
            self.evaluate(company=self.beta)
        self.client.force_login(self.beta)
        self.assertEqual(self.client.get(reverse("evaluate_placement", args=[self.app.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("evaluate_placement", args=[self.app.pk]),
                                          EVALUATION_POST).status_code, 404)

    def test_evaluation_ratings_must_be_1_to_5(self):
        self.accept()
        self.approve()
        self.client.force_login(self.acme)
        self.client.post(reverse("evaluate_placement", args=[self.app.pk]), {**EVALUATION_POST, "teamwork": "6"})
        self.assertFalse(Evaluation.objects.exists())

    def test_completion_needs_an_evaluation(self):
        self.accept()
        self.approve()
        with self.assertRaises(ValidationError):
            services.complete_placement(self.coordinator, self.app.pk, "Pass")
        self.client.force_login(self.coordinator)
        self.client.post(reverse("coordinator:complete", args=[self.app.pk]), {"result": "Pass"})
        self.app.refresh_from_db()
        self.assertEqual(self.app.placement_status, App.PLACEMENT_APPROVED)

        self.evaluate()
        self.client.post(reverse("coordinator:complete", args=[self.app.pk]),
                         {"result": "Fail", "comment": "Too many absences."})
        self.app.refresh_from_db()
        self.assertEqual(self.app.placement_status, App.PLACEMENT_COMPLETED)
        self.assertEqual(self.app.final_result, "Fail")
        self.assertEqual(self.app.final_comment, "Too many absences.")

    def test_completion_needs_pass_or_fail(self):
        self.accept()
        self.approve()
        self.evaluate()
        with self.assertRaises(ValidationError):
            services.complete_placement(self.coordinator, self.app.pk, "Maybe")

    def test_rejected_placement_cannot_be_completed(self):
        self.accept()
        services.reject_placement(self.coordinator, self.app.pk, "No")
        with self.assertRaises(ValidationError):
            services.complete_placement(self.coordinator, self.app.pk, "Pass")

    def test_student_reads_the_evaluation_only_after_completion(self):
        self.accept()
        self.approve()
        self.evaluate()
        url = reverse("placement_evaluation", args=[self.app.pk])
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 404)
        services.complete_placement(self.coordinator, self.app.pk, "Pass")
        response = self.client.get(url)
        self.assertContains(response, "Reliable and curious.")
        self.assertContains(self.client.get(reverse("my_applications")), url)

        self.client.force_login(self.other_student)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_coordinator_reads_evaluations(self):
        self.accept()
        self.approve()
        evaluation = self.evaluate()
        self.client.force_login(self.coordinator)
        listing = self.client.get(reverse("coordinator:evaluations"))
        self.assertContains(listing, "Sara Ali")
        self.assertContains(listing, "Acme")
        detail = self.client.get(reverse("coordinator:evaluation_detail", args=[evaluation.pk]))
        self.assertContains(detail, "Reliable and curious.")
        self.assertContains(detail, "Complete placement")


@override_settings(MAPS_ENABLED=False)
class DashboardAndListTests(PlacementFixture):
    def test_dashboard_counts(self):
        unplaced = make_student("hagop")
        make_application(unplaced, make_internship(self.beta, "Ops"))
        self.accept()
        self.approve()
        karim = self.accept(make_application(self.other_student, make_internship(self.beta, "Data")),
                            company=self.beta)
        counts = selectors.dashboard_counts()
        self.assertEqual(counts["waiting"], 1)
        self.assertEqual(counts["approved"], 1)
        self.assertEqual(counts["placed_students"], 1)
        self.assertEqual(counts["unplaced_students"], 2)
        self.assertEqual(counts["evaluations_missing"], 1)
        self.assertEqual(counts["evaluations_received"], 0)

        self.evaluate()
        counts = selectors.dashboard_counts()
        self.assertEqual((counts["evaluations_missing"], counts["evaluations_received"]), (0, 1))
        services.complete_placement(self.coordinator, self.app.pk, "Pass")
        counts = selectors.dashboard_counts()
        self.assertEqual((counts["approved"], counts["completed"], counts["placed_students"]), (0, 1, 1))

        self.client.force_login(self.coordinator)
        response = self.client.get(reverse("dashboards:coordinator"))
        self.assertContains(response, "Needs your attention")
        self.assertContains(response, reverse("coordinator:placement_detail", args=[karim.pk]))

    def test_placements_filter_and_search(self):
        self.accept()
        self.approve()
        beta_app = self.accept(make_application(self.other_student, make_internship(self.beta, "Data")),
                               company=self.beta)
        self.client.force_login(self.coordinator)
        url = reverse("coordinator:placements")
        response = self.client.get(url, {"status": "Pending"})
        self.assertContains(response, "Karim Nassar")
        self.assertNotContains(response, "Sara Ali")
        response = self.client.get(url, {"q": "acme"})
        self.assertContains(response, "Sara Ali")
        self.assertNotContains(response, "Karim Nassar")
        response = self.client.get(url, {"q": "karim"})
        self.assertContains(response, reverse("coordinator:placement_detail", args=[beta_app.pk]))

    def test_student_status_uses_the_first_rule_that_applies(self):
        none = make_student("nobody", full_name="No Body")
        applied = make_student("applied", full_name="Ap Plied")
        make_application(applied, self.listing)
        self.accept()                                          # Sara: awaiting
        rejected = self.accept(make_application(self.other_student, make_internship(self.beta, "Data")),
                               company=self.beta)
        services.reject_placement(self.coordinator, rejected.pk, "No")   # Karim: rejected

        def state(user):
            return selectors.students_with_status().get(pk=user.pk).placement_state

        self.assertEqual(state(none), "none")
        self.assertEqual(state(applied), "applied")
        self.assertEqual(state(self.student), "awaiting")
        self.assertEqual(state(self.other_student), "rejected")
        self.approve()
        self.assertEqual(state(self.student), "placed")
        self.evaluate()
        services.complete_placement(self.coordinator, self.app.pk, "Pass")
        self.assertEqual(state(self.student), "completed")

        self.client.force_login(self.coordinator)
        response = self.client.get(reverse("coordinator:students"), {"status": "rejected"})
        self.assertContains(response, reverse("coordinator:student_detail", args=[self.other_student.pk]))
        self.assertNotContains(response, reverse("coordinator:student_detail", args=[self.student.pk]))
        response = self.client.get(reverse("coordinator:students"), {"q": "sara"})
        self.assertContains(response, "Completed")
        self.assertNotContains(response, reverse("coordinator:student_detail", args=[self.other_student.pk]))

    def test_student_detail_is_read_only(self):
        self.accept()
        self.client.force_login(self.coordinator)
        url = reverse("coordinator:student_detail", args=[self.student.pk])
        response = self.client.get(url)
        self.assertContains(response, "Sara Ali")
        self.assertContains(response, "Backend Intern")
        self.assertContains(response, "Read-only")
        self.assertNotContains(response, "<textarea")
        self.assertNotContains(response, 'type="submit">Save')
        self.assertEqual(self.client.post(url, {"full_name": "Changed"}).status_code, 200)
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.full_name, "Sara Ali")
        # Student pages are for students only
        self.assertEqual(self.client.get(reverse("student_profile")).status_code, 403)
        self.assertEqual(self.client.get(reverse("coordinator:student_detail", args=[self.acme.pk])).status_code, 404)


class ProfileTests(PlacementFixture):
    def test_coordinator_edits_contact_details_but_not_the_role(self):
        self.client.force_login(self.coordinator)
        response = self.client.post(reverse("coordinator:profile"), {
            "first_name": "Nora", "last_name": "Haddad", "email": "nora@haigazian.edu.lb",
            "department": "Career Services", "phone": "+961 1 000 000", "office": "B-204",
            "role": Roles.STUDENT})
        self.assertRedirects(response, reverse("coordinator:profile"))
        self.coordinator.refresh_from_db()
        self.assertEqual((self.coordinator.department, self.coordinator.phone, self.coordinator.office),
                         ("Career Services", "+961 1 000 000", "B-204"))
        self.assertEqual(self.coordinator.role, Roles.COORDINATOR)
        self.assertContains(self.client.get(reverse("coordinator:profile")), "University Coordinator")

    def test_email_must_be_unique(self):
        self.client.force_login(self.coordinator)
        response = self.client.post(reverse("coordinator:profile"), {
            "first_name": "Nora", "last_name": "Haddad", "email": self.acme.email.upper()})
        self.assertContains(response, "Another account already uses this email address.")


class AccessTests(PlacementFixture):
    def coordinator_urls(self):
        self.accept()
        self.approve()
        evaluation = self.evaluate()
        return {
            "get": [reverse("dashboards:coordinator"), reverse("coordinator:queue"),
                    reverse("coordinator:placements"),
                    reverse("coordinator:placement_detail", args=[self.app.pk]),
                    reverse("coordinator:students"),
                    reverse("coordinator:student_detail", args=[self.student.pk]),
                    reverse("coordinator:student_cv", args=[self.student.pk]),
                    reverse("coordinator:evaluations"),
                    reverse("coordinator:evaluation_detail", args=[evaluation.pk]),
                    reverse("coordinator:profile")],
            "post": [reverse("coordinator:approve", args=[self.app.pk]),
                     reverse("coordinator:reject", args=[self.app.pk]),
                     reverse("coordinator:complete", args=[self.app.pk]),
                     reverse("coordinator:profile")],
        }

    def test_students_and_company_reps_get_403_on_every_coordinator_page(self):
        urls = self.coordinator_urls()
        for user in (self.student, self.acme):
            self.client.force_login(user)
            for method, paths in urls.items():
                for path in paths:
                    response = getattr(self.client, method)(path)
                    self.assertEqual(response.status_code, 403, f"{user.role} {method} {path}")
        self.app.refresh_from_db()
        self.assertEqual(self.app.placement_status, App.PLACEMENT_APPROVED)

    def test_anonymous_visitors_go_to_login(self):
        urls = self.coordinator_urls()
        for method, paths in urls.items():
            for path in paths:
                response = getattr(self.client, method)(path)
                self.assertEqual(response.status_code, 302, path)
                self.assertIn(reverse("accounts:login"), response["Location"])

    def test_coordinator_cannot_open_django_admin_even_as_staff(self):
        self.coordinator.is_staff = True
        self.coordinator.save()
        self.client.force_login(self.coordinator)
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])

    def test_coordinator_cannot_create_listings_or_apply(self):
        self.client.force_login(self.coordinator)
        for path in (reverse("dashboards:internship_create"),
                     reverse("apply_internship", args=[self.listing.public_id]),
                     reverse("dashboards:internship_edit", args=[self.listing.public_id]),
                     reverse("dashboards:internship_delete", args=[self.listing.public_id])):
            self.assertEqual(self.client.get(path).status_code, 403, path)

    def test_company_sees_only_its_own_applicants_and_student_only_their_own(self):
        beta_app = make_application(self.other_student, make_internship(self.beta, "Zeta Analytics Intern"))
        self.client.force_login(self.acme)
        response = self.client.get(reverse("company_applications"))
        self.assertContains(response, "Sara Ali")
        self.assertNotContains(response, "Karim Nassar")
        self.assertEqual(self.client.get(reverse("listing_applicants", args=[beta_app.listing.public_id])).status_code, 404)

        self.client.force_login(self.student)
        response = self.client.get(reverse("my_applications"))
        self.assertContains(response, "Backend Intern")
        self.assertNotContains(response, "Zeta Analytics Intern")


class AssistantToolTests(PlacementFixture):
    def test_coordinator_tools_answer_the_two_questions(self):
        self.accept()
        names = {t["function"]["name"] for t in tools_for_role(Roles.COORDINATOR)}
        self.assertIn("count_pending_placements", names)
        self.assertIn("list_students_without_placement", names)

        pending = json.loads(run_tool("count_pending_placements", "{}", self.coordinator))
        self.assertEqual(pending["waiting_for_approval"], 1)
        self.assertEqual(pending["placements"][0]["student"], "Sara Ali")

        unplaced = json.loads(run_tool("list_students_without_placement", "{}", self.coordinator))
        self.assertEqual(unplaced["students_without_placement"], 2)
        self.assertIn({"name": "Sara", "status": "Awaiting approval"}, unplaced["students"])

    def test_other_roles_cannot_use_the_coordinator_tools(self):
        for user in (self.student, self.acme):
            names = {t["function"]["name"] for t in tools_for_role(user.role)}
            self.assertNotIn("count_pending_placements", names)
            result = json.loads(run_tool("count_pending_placements", "{}", user))
            self.assertEqual(result, {"error": "This tool is not available."})
