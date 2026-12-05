from django.db import models
from django.contrib.auth.models import AbstractUser


class Roles:
    """The four HUIntern roles. Use these constants instead of raw strings."""
    STUDENT = "student"
    COORDINATOR = "coordinator"
    SUPERVISOR = "supervisor"          # faculty supervisor
    COMPANY_REP = "company_rep"


ROLE_CHOICES = [
        (Roles.STUDENT, "Student"),
        (Roles.COORDINATOR, "University Coordinator"),
        (Roles.SUPERVISOR, "Faculty Supervisor"),
        (Roles.COMPANY_REP, "Company Representative"),
]


class User(AbstractUser):
    email = models.EmailField(unique=True) # one account per email
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="student")
    company_name = models.CharField(max_length=150, blank=True) #only used by company reps

    def has_role(self, *roles):
        return self.is_superuser or self.role in roles

    @property
    def is_student(self):
        return self.role == Roles.STUDENT

    @property
    def is_coordinator(self):
        return self.role == Roles.COORDINATOR

    @property
    def is_faculty_supervisor(self):
        return self.role == Roles.SUPERVISOR

    @property
    def is_company_rep(self):
        return self.role == Roles.COMPANY_REP

    @property
    def display_name(self):
        return self.get_full_name() or self.username
