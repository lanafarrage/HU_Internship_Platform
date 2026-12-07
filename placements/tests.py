"""STH-46 (approval), STH-47 (supervisor assignment), STH-48 (progress reports),
STH-49 (faculty feedback), STH-50 (evaluations)."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse

from accounts.factories import make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from documents.models import Placement
from internships import services as application_services

from . import services
from .models import Evaluation, ProgressReport

APPROVED = Placement.Status.APPROVED
REJECTED = Placement.Status.REJECTED

REPORT = {"title": "Week 1", "tasks_completed": "Built the login page", "hours_worked": 30}
EVALUATION = {
    "kind": "final", "technical_skills": 4, "communication": 5, "professionalism": 5,
    "teamwork": 4, "overall_rating": 4, "strengths": "Fast learner", "areas_for_improvement": "Testing",
}


class PlacementWorkflowBase(TestCase):
    def setUp(self):
        self.company = make_company("acme")
        self.other_company = make_company("beta")
        self.student = make_student("sara")
        self.other_student = make_student("karim")
        self.coordinator = make_user(Roles.COORDINATOR, "coord")
        self.supervisor = make_user(Roles.SUPERVISOR, "drk")
        self.other_supervisor = make_user(Roles.SUPERVISOR, "drx")
        self.listing = make_internship(self.company, "Front End Intern")
        app = make_application(self.student, self.listing)
        application_services.change_application_status(self.company, app.pk, "Accepted")
        self.placement = Placement.objects.get(application=app)

    def approve_and_assign(self):
        services.decide_placement(self.coordinator, self.placement.pk, APPROVED)
        services.assign_supervisor(self.coordinator, self.placement.pk, self.supervisor.pk)
        self.placement.refresh_from_db()


class ApprovalTests(PlacementWorkflowBase):
    def test_coordinator_sees_proposed_placement(self):
        self.client.force_login(self.coordinator)
        response = self.client.get(reverse("dashboards:coordinator"))
        self.assertContains(response, "Front End Intern")

    def test_coordinator_approves_with_decision_details(self):
        self.client.force_login(self.coordinator)
        self.client.post(reverse("placements:decide", args=[self.placement.pk]),
                         {"decision": "approved", "note": "Looks good"})
        self.placement.refresh_from_db()
        self.assertEqual(self.placement.status, APPROVED)
        self.assertEqual(self.placement.decided_by, self.coordinator)
        self.assertEqual(self.placement.decision_note, "Looks good")
        self.assertIsNotNone(self.placement.decided_at)

    def test_rejection_needs_a_reason(self):
        with self.assertRaises(ValidationError):
            services.decide_placement(self.coordinator, self.placement.pk, REJECTED, "")
        services.decide_placement(self.coordinator, self.placement.pk, REJECTED, "Not accredited")
        self.placement.refresh_from_db()
        self.assertEqual(self.placement.status, REJECTED)

    def test_cannot_decide_twice(self):
        services.decide_placement(self.coordinator, self.placement.pk, APPROVED)
        with self.assertRaises(ValidationError):
            services.decide_placement(self.coordinator, self.placement.pk, REJECTED, "changed my mind")

    def test_only_coordinators_can_decide(self):
        for user in (self.student, self.company, self.supervisor):
            with self.assertRaises(PermissionDenied):
                services.decide_placement(user, self.placement.pk, APPROVED)
            self.client.force_login(user)
            response = self.client.post(reverse("placements:decide", args=[self.placement.pk]),
                                        {"decision": "approved"})
            self.assertEqual(response.status_code, 403)
        self.placement.refresh_from_db()
        self.assertEqual(self.placement.status, Placement.Status.PROPOSED)

    def test_student_sees_the_decision(self):
        services.decide_placement(self.coordinator, self.placement.pk, APPROVED, "Approved for credit")
        self.client.force_login(self.student)
        response = self.client.get(reverse("placements:detail", args=[self.placement.pk]))
        self.assertContains(response, "Approved for credit")

    def test_other_users_cannot_see_the_placement(self):
        for user in (self.other_student, self.other_company, self.supervisor):
            self.client.force_login(user)
            response = self.client.get(reverse("placements:detail", args=[self.placement.pk]))
            self.assertEqual(response.status_code, 404, user.username)


class SupervisorAssignmentTests(PlacementWorkflowBase):
    def test_assign_only_after_approval(self):
        with self.assertRaises(ValidationError):
            services.assign_supervisor(self.coordinator, self.placement.pk, self.supervisor.pk)

    def test_assignment_is_recorded_and_shown_to_supervisor(self):
        services.decide_placement(self.coordinator, self.placement.pk, APPROVED)
        self.client.force_login(self.coordinator)
        self.client.post(reverse("placements:assign_supervisor", args=[self.placement.pk]),
                         {"supervisor": self.supervisor.pk})
        self.placement.refresh_from_db()
        self.assertEqual(self.placement.faculty_supervisor, self.supervisor)
        self.assertEqual(self.placement.supervisor_assigned_by, self.coordinator)

        self.client.force_login(self.supervisor)
        self.assertContains(self.client.get(reverse("dashboards:supervisor")), "Sara")
        self.client.force_login(self.other_supervisor)
        self.assertNotContains(self.client.get(reverse("dashboards:supervisor")), "Front End Intern")

    def test_only_faculty_supervisors_can_be_assigned(self):
        services.decide_placement(self.coordinator, self.placement.pk, APPROVED)
        with self.assertRaises(ValidationError):
            services.assign_supervisor(self.coordinator, self.placement.pk, self.company.pk)

    def test_unauthorized_users_cannot_assign(self):
        services.decide_placement(self.coordinator, self.placement.pk, APPROVED)
        for user in (self.student, self.company, self.supervisor):
            with self.assertRaises(PermissionDenied):
                services.assign_supervisor(user, self.placement.pk, self.supervisor.pk)
            self.client.force_login(user)
            response = self.client.post(reverse("placements:assign_supervisor", args=[self.placement.pk]),
                                        {"supervisor": self.supervisor.pk})
            self.assertEqual(response.status_code, 403)
        self.placement.refresh_from_db()
        self.assertIsNone(self.placement.faculty_supervisor)


class ProgressReportTests(PlacementWorkflowBase):
    def test_no_reports_before_approval(self):
        with self.assertRaises(ValidationError):
            services.submit_progress_report(self.student, self.placement.pk, REPORT)

    def test_student_submits_report_and_sees_confirmation(self):
        self.approve_and_assign()
        self.client.force_login(self.student)
        response = self.client.post(reverse("placements:report_create", args=[self.placement.pk]),
                                    REPORT, follow=True)
        self.assertContains(response, "Report submitted")
        report = ProgressReport.objects.get()
        self.assertEqual((report.student, report.placement), (self.student, self.placement))
        self.assertEqual(report.status, ProgressReport.Status.SUBMITTED)
        self.assertContains(self.client.get(reverse("placements:report_list")), "Week 1")

    def test_cannot_report_on_someone_elses_placement(self):
        self.approve_and_assign()
        with self.assertRaises(PermissionDenied):
            services.submit_progress_report(self.other_student, self.placement.pk, REPORT)
        self.client.force_login(self.other_student)
        response = self.client.get(reverse("placements:report_create", args=[self.placement.pk]))
        self.assertEqual(response.status_code, 404)

    def test_period_end_must_follow_start(self):
        self.approve_and_assign()
        from datetime import date
        with self.assertRaises(ValidationError):
            services.submit_progress_report(self.student, self.placement.pk, {
                **REPORT, "period_start": date(2026, 5, 10), "period_end": date(2026, 5, 1)})


class FeedbackTests(PlacementWorkflowBase):
    def setUp(self):
        super().setUp()
        self.approve_and_assign()
        self.report = services.submit_progress_report(self.student, self.placement.pk, REPORT)

    def test_assigned_supervisor_saves_feedback_student_sees_it(self):
        self.client.force_login(self.supervisor)
        self.assertContains(self.client.get(reverse("placements:report_list")), "Week 1")
        self.client.post(reverse("placements:report_feedback", args=[self.report.pk]),
                         {"feedback": "Great progress", "status": "reviewed"})
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, ProgressReport.Status.REVIEWED)
        self.assertEqual(self.report.feedback_by, self.supervisor)

        self.client.force_login(self.student)
        self.assertContains(
            self.client.get(reverse("placements:report_detail", args=[self.report.pk])), "Great progress")

    def test_other_supervisor_cannot_view_or_review(self):
        self.client.force_login(self.other_supervisor)
        self.assertEqual(
            self.client.get(reverse("placements:report_detail", args=[self.report.pk])).status_code, 404)
        response = self.client.post(reverse("placements:report_feedback", args=[self.report.pk]),
                                    {"feedback": "Hijack", "status": "reviewed"})
        self.assertEqual(response.status_code, 403)
        self.report.refresh_from_db()
        self.assertEqual(self.report.feedback, "")

    def test_company_cannot_see_progress_reports(self):
        self.client.force_login(self.company)
        self.assertEqual(
            self.client.get(reverse("placements:report_detail", args=[self.report.pk])).status_code, 403)


class EvaluationTests(PlacementWorkflowBase):
    def setUp(self):
        super().setUp()
        self.approve_and_assign()

    def test_company_and_faculty_submit_linked_evaluations(self):
        # Companies now use the university's "Evaluation of Intern" form in the UI
        # (placements/test_intern_report.py); the rating evaluation stays available as a service.
        services.submit_evaluation(self.company, self.placement.pk, EVALUATION)
        self.client.force_login(self.supervisor)
        self.client.post(reverse("placements:evaluation_create", args=[self.placement.pk]), EVALUATION)

        company_eval = Evaluation.objects.get(evaluator=self.company)
        faculty_eval = Evaluation.objects.get(evaluator=self.supervisor)
        self.assertEqual(company_eval.evaluator_type, Evaluation.EvaluatorType.COMPANY)
        self.assertEqual(faculty_eval.evaluator_type, Evaluation.EvaluatorType.FACULTY)
        self.assertEqual(company_eval.student, self.student)

        self.client.force_login(self.student)
        response = self.client.get(reverse("placements:evaluation_list"))
        self.assertContains(response, "Company supervisor")
        self.assertContains(response, "Faculty supervisor")

    def test_company_is_sent_to_the_university_evaluation_form(self):
        self.client.force_login(self.company)
        response = self.client.get(reverse("placements:evaluation_create", args=[self.placement.pk]))
        self.assertRedirects(response, reverse(
            "placements:intern_report_create", args=[self.placement.application_id]),
            fetch_redirect_response=False)

    def test_unrelated_users_cannot_evaluate(self):
        for user in (self.other_company, self.other_supervisor):
            with self.assertRaises(PermissionDenied):
                services.submit_evaluation(user, self.placement.pk, EVALUATION)
        for user in (self.student, self.coordinator):
            self.client.force_login(user)
            response = self.client.post(
                reverse("placements:evaluation_create", args=[self.placement.pk]), EVALUATION)
            self.assertEqual(response.status_code, 403)
        self.assertFalse(Evaluation.objects.exists())

    def test_one_evaluation_per_kind(self):
        services.submit_evaluation(self.company, self.placement.pk, EVALUATION)
        with self.assertRaises(ValidationError):
            services.submit_evaluation(self.company, self.placement.pk, EVALUATION)
        services.submit_evaluation(self.company, self.placement.pk, {**EVALUATION, "kind": "midterm"})
        self.assertEqual(Evaluation.objects.count(), 2)

    def test_visibility(self):
        evaluation = services.submit_evaluation(self.company, self.placement.pk, EVALUATION)
        url = reverse("placements:evaluation_detail", args=[evaluation.pk])
        for user, status in [(self.student, 200), (self.supervisor, 200), (self.coordinator, 200),
                             (self.company, 200), (self.other_student, 404),
                             (self.other_supervisor, 404), (self.other_company, 404)]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, status, user.username)
