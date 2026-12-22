"""Create demo accounts and data for trying out Sprint 2 locally.

    python manage.py seed_demo

Safe to run more than once: existing demo users are left as they are.
Coordinators can't sign up on the site, so this is also the quickest way to get
one of each role. Never run this in production.
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Roles, User
from dashboards.models import Internship
from coordinator import services as coordinator_services
from internships import services as application_services
from internships.models import InternshipApplication
from profiles.models import CompanyProfile, Skill, StudentProfile, StudentSkill

DEMO_PASSWORD = "HUIntern-demo-2026"     # local demo data only

USERS = [
    # username, first, last, email, role, company
    ("coordinator", "Nora", "Haddad", "coordinator@haigazian.edu.lb", Roles.COORDINATOR, ""),
    ("acme_hr", "Lea", "Mansour", "hr@acme-software.example", Roles.COMPANY_REP, "Acme Software"),
    ("cedar_hr", "Joe", "Saad", "talent@cedar-data.example", Roles.COMPANY_REP, "Cedar Data"),
    ("2510001", "Sara", "Ali", "2510001@students.haigazian.edu.lb", Roles.STUDENT, ""),
    ("2510002", "Karim", "Nassar", "2510002@students.haigazian.edu.lb", Roles.STUDENT, ""),
    ("2510003", "Maya", "Aoun", "2510003@students.haigazian.edu.lb", Roles.STUDENT, ""),
    ("2510004", "Hagop", "Derderian", "2510004@students.haigazian.edu.lb", Roles.STUDENT, ""),
]

PROFILES = {
    "2510001": dict(major="Computer Science", year_of_study=3,
                    home_address="Hamra, Beirut",
                    about_me="Computer science student who loves building clean, accessible web interfaces.",
                    experience="Built the front end of a university club website with React. Freelance landing pages.",
                    education="BS Computer Science, Haigazian University (expected 2027)",
                    skills=[("JavaScript", "advanced"), ("React", "intermediate"), ("HTML", "advanced"),
                            ("CSS", "advanced"), ("Git", "intermediate")]),
    "2510002": dict(major="Computer Science", year_of_study=4,
                    home_address="Jounieh",
                    about_me="Interested in data and backend systems.",
                    experience="Teaching assistant for Intro to Programming. Built a Django app for a course project.",
                    education="BS Computer Science, Haigazian University (expected 2026)",
                    skills=[("Python", "advanced"), ("Django", "intermediate"), ("SQL", "intermediate"),
                            ("Pandas", "beginner")]),
    "2510003": dict(major="Mathematics", year_of_study=3,
                    home_address="Achrafieh, Beirut",
                    about_me="Detail-oriented student who enjoys statistics and visualisation.",
                    experience="Data entry and reporting internship at a local NGO.",
                    education="BS Mathematics with a minor in Computer Science",
                    skills=[("Python", "intermediate"), ("SQL", "advanced"), ("Excel", "advanced"),
                            ("Power BI", "intermediate")]),
    "2510004": dict(major="Computer Science", year_of_study=2,
                    home_address="Zahle",
                    about_me="Networking enthusiast.",
                    experience="Helped set up the lab network at school.",
                    education="BS Computer Science, Haigazian University (expected 2027)",
                    skills=[("Linux", "intermediate"), ("Networking", "intermediate"), ("JavaScript", "beginner")]),
}

COMPANY_PROFILES = {
    "acme_hr": dict(location="Hamra Street, Beirut", working_hours="Monday to Friday, 9:00 to 17:00",
                    overview="Acme Software builds web and mobile products for retailers across the region. "
                             "Interns join a product squad, ship real features and get weekly mentoring."),
    "cedar_hr": dict(location="Kaslik, Jounieh", working_hours="Monday to Friday, 8:30 to 16:30",
                     overview="Cedar Data helps banks and NGOs turn their data into decisions: dashboards, "
                              "forecasting and data engineering."),
}

INTERNSHIPS = [
    # company, title, category, skills, location, address, duration, description
    ("acme_hr", "Front End Developer Intern", "Software Engineering",
     "JavaScript, React, HTML, CSS, Git", "Beirut", "Hamra Street, Beirut", "3 months",
     "Join our product team to build responsive React interfaces for our customers."),
    ("acme_hr", "Backend Python Intern", "Software Engineering",
     "Python, Django, SQL, REST APIs", "Beirut", "Badaro, Beirut", "3 months",
     "Help us design and build REST APIs with Django and PostgreSQL."),
    ("cedar_hr", "Data Analyst Intern", "Data Science",
     "Python, SQL, Excel, Power BI", "Jounieh", "Kaslik, Jounieh", "2 months",
     "Analyse customer data, build dashboards and present insights to the business team."),
    ("cedar_hr", "Cybersecurity Intern", "Cybersecurity",
     "Linux, Networking, Python", "Remote", "", "6 months",
     "Monitor alerts and help harden our cloud infrastructure. Fully remote."),
]


class Command(BaseCommand):
    help = "Create demo users, internships, applications and placements for local testing."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG or not set(settings.ALLOWED_HOSTS) <= {"localhost", "127.0.0.1", "[::1]"}:
            raise CommandError("Demo accounts can only be seeded in a local development instance.")
        users = {}
        for username, first, last, email, role, company in USERS:
            user, created = User.objects.get_or_create(username=username, defaults=dict(
                first_name=first, last_name=last, email=email, role=role, company_name=company))
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            users[username] = user

        coordinator = users["coordinator"]
        if not coordinator.department:
            coordinator.department = "Office of Career Services"
            coordinator.phone = "+961 1 349 230"
            coordinator.office = "Main building, room 204"
            coordinator.save(update_fields=["department", "phone", "office"])

        for username, data in PROFILES.items():
            data = dict(data)
            skills = data.pop("skills")
            user = users[username]
            profile, created = StudentProfile.objects.get_or_create(
                user=user, defaults={"full_name": user.get_full_name(), **data})
            if not created and not profile.major:     # demo data from before majors existed
                profile.major, profile.year_of_study = data["major"], data["year_of_study"]
                profile.save(update_fields=["major", "year_of_study"])
            for name, level in skills:
                skill = Skill.objects.filter(name__iexact=name).first() or Skill.objects.create(name=name)
                StudentSkill.objects.get_or_create(profile=profile, skill=skill, defaults={"level": level})

        for username, data in COMPANY_PROFILES.items():
            CompanyProfile.objects.get_or_create(user=users[username], defaults=data)

        deadline = timezone.localdate() + timedelta(days=30)
        listings = {}
        for company, title, category, skills, location, address, duration, description in INTERNSHIPS:
            listing, _ = Internship.objects.get_or_create(
                company=users[company], title=title, defaults=dict(
                    category=category, required_skills=skills, location=location,
                    workplace_address=address, duration=duration, description=description,
                    deadline=deadline))
            listings[title] = listing

        def apply(student, title, letter=""):
            application, _ = InternshipApplication.objects.get_or_create(
                listing=listings[title], student=users[student].profile, defaults={"cover_letter": letter})
            return application

        apply("2510001", "Front End Developer Intern", "I'd love to bring my React experience to Acme.")
        apply("2510004", "Front End Developer Intern")
        apply("2510002", "Front End Developer Intern")
        apply("2510002", "Backend Python Intern", "I built a Django project and want to go further with APIs.")
        apply("2510003", "Data Analyst Intern", "Dashboards and SQL are what I enjoy most.")
        apply("2510002", "Data Analyst Intern")

        def accept(company, application):
            if application.status == "Pending":
                application_services.change_application_status(users[company], application.pk, "Accepted")
            application.refresh_from_db()

        def approve(application, note):
            # Skipped when local testing already moved the application somewhere else
            if application.status == "Accepted" and application.placement_status == InternshipApplication.PLACEMENT_PENDING:
                coordinator_services.approve_placement(coordinator, application.pk, note)
            application.refresh_from_db()

        def application_of(student, title):
            return InternshipApplication.objects.get(listing=listings[title], student=users[student].profile)

        # Acme accepts Sara -> waits in the coordinator's approval queue
        accept("acme_hr", application_of("2510001", "Front End Developer Intern"))

        # Cedar accepts Maya, the coordinator approves, Cedar evaluates -> ready to complete
        maya_app = application_of("2510003", "Data Analyst Intern")
        accept("cedar_hr", maya_app)
        approve(maya_app, "Meets the credit requirements.")
        if maya_app.placement_status == InternshipApplication.PLACEMENT_APPROVED and not maya_app.evaluation_or_none:
            application_services.submit_evaluation(users["cedar_hr"], maya_app.pk, {
                "technical_skills": 4, "communication": 5, "punctuality": 5, "teamwork": 4,
                "comments": "Maya cleaned our sales data and built a Power BI dashboard the team now uses weekly.",
                "would_hire": True,
            })

        # Acme accepts Karim for the backend role and the coordinator approves (no evaluation yet).
        # Cedar also accepts Karim -> in the queue with an "already placed" warning.
        karim_backend = application_of("2510002", "Backend Python Intern")
        accept("acme_hr", karim_backend)
        approve(karim_backend, "")
        accept("cedar_hr", application_of("2510002", "Data Analyst Intern"))

        self.stdout.write(self.style.SUCCESS("Demo data ready."))
        self.stdout.write(
            "Users: " + ", ".join(f"{u} ({r})" for u, _f, _l, _e, r, _c in USERS)
            + "\nAll demo users share the DEMO_PASSWORD set in accounts/management/commands/seed_demo.py.")
