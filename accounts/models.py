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
    # Contact details shown on the coordinator's profile (optional for every role)
    department = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    office = models.CharField(max_length=100, blank=True)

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
        """The person's name, never their ID when a name is known anywhere:
        account name -> student profile name -> company name -> username."""
        full_name = self.get_full_name().strip()
        if full_name:
            return full_name
        if self.role == Roles.STUDENT:
            profile = getattr(self, "profile", None) if self.pk else None
            if profile and profile.full_name and profile.full_name != self.username:
                return profile.full_name
        if self.role == Roles.COMPANY_REP and self.company_name:
            return self.company_name
        return self.username

    @property
    def initial(self):
        return self.display_name[:1].upper()
