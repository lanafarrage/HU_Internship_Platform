"""Small helpers to build test data quickly (no password hashing)."""
from datetime import timedelta
from itertools import count

from django.utils import timezone

from accounts.models import Roles, User
from dashboards.models import Internship
from internships.models import InternshipApplication
from profiles.models import Skill, StudentProfile, StudentSkill

_ids = count(1)


def make_user(role, username=None, **extra):
    n = next(_ids)
    username = username or f"{role}{n}"
    return User.objects.create(
        username=username, email=f"{username}@example.test", role=role,
        first_name=extra.pop("first_name", username.title()), **extra)


def make_student(username=None, skills=(), **profile):
    user = make_user(Roles.STUDENT, username)
    student = StudentProfile.objects.create(
        user=user, full_name=profile.pop("full_name", user.get_full_name() or user.username), **profile)
    for name in skills:
        skill, _ = Skill.objects.get_or_create(name=name)
        StudentSkill.objects.create(profile=student, skill=skill)
    return user


def make_company(username=None, company_name="Acme"):
    return make_user(Roles.COMPANY_REP, username, company_name=company_name)


def make_internship(company, title="Backend Intern", **extra):
    defaults = dict(
        description="Build APIs", required_skills="Python, Django, SQL", category="Software Engineering",
        deadline=timezone.localdate() + timedelta(days=30), location="Beirut")
    defaults.update(extra)
    return Internship.objects.create(company=company, title=title, **defaults)


def make_application(student_user, internship, **extra):
    return InternshipApplication.objects.create(listing=internship, student=student_user.profile, **extra)



def sample_pdf():
    """A small valid PDF for upload tests."""
    from io import BytesIO

    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with BytesIO() as output:
        writer.write(output)
        return output.getvalue()
