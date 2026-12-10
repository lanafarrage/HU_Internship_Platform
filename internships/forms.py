from django import forms
from django.utils import timezone

from profiles.models import StudentProfile

from .models import InternshipApplication

MAX_CV_BYTES = 5 * 1024 * 1024
ALLOWED_CV_EXTENSIONS = ('.pdf', '.docx')


def validate_cv_file(cv):
    """Shared by the profile form and the application form."""
    if cv and hasattr(cv, 'content_type'):
        if not cv.name.lower().endswith(ALLOWED_CV_EXTENSIONS):
            raise forms.ValidationError('CV must be a PDF or DOCX file.')
        if cv.size > MAX_CV_BYTES:
            raise forms.ValidationError('CV must be 5 MB or smaller.')
    return cv


class StudentProfileForm(forms.ModelForm):
    """Full name and university ID are not here: they come from the login account."""

    class Meta:
        model = StudentProfile
        fields = ('major', 'year_of_study', 'home_address', 'about_me', 'experience', 'education', 'cv')
        widgets = {
            'about_me': forms.Textarea(attrs={'rows': 4}),
            'experience': forms.Textarea(attrs={'rows': 4}),
            'education': forms.Textarea(attrs={'rows': 3}),
        }
        help_texts = {
            'cv': 'Accepted: PDF or DOCX, up to 5 MB. It is sent automatically with every application.',
            'home_address': 'Used to estimate your commute to each internship, e.g. "Hamra, Beirut".',
            'major': 'Companies see your major and year of study when you apply.',
        }

    def clean_cv(self):
        return validate_cv_file(self.cleaned_data.get('cv'))


class AccountNameForm(forms.Form):
    """Only offered when the login account has no name yet (older accounts)."""
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)

    def clean_first_name(self):
        return self.cleaned_data['first_name'].strip()

    def clean_last_name(self):
        return self.cleaned_data['last_name'].strip()


class ApplicationCVForm(forms.Form):
    cv = forms.FileField(required=False, label='Upload a CV')

    def clean_cv(self):
        return validate_cv_file(self.cleaned_data.get('cv'))


class InterviewForm(forms.Form):
    interview_at = forms.DateTimeField(
        label='Date and time',
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M'],
        widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
    )
    interview_mode = forms.ChoiceField(label='Format', choices=InternshipApplication.INTERVIEW_MODES)
    interview_location = forms.CharField(
        label='Where', max_length=255, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Address, meeting link or phone number'}))
    interview_notes = forms.CharField(
        label='Note to the student', required=False,
        widget=forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional, e.g. who they will meet'}))

    def clean_interview_at(self):
        when = self.cleaned_data['interview_at']
        if when <= timezone.now():
            raise forms.ValidationError('Pick a date and time in the future.')
        return when

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('interview_mode') in ('in_person', 'online') and not cleaned.get('interview_location', '').strip():
            self.add_error('interview_location', 'Add the address or the meeting link.')
        return cleaned


RATING_CHOICES = [(n, str(n)) for n in range(1, 6)]


class EvaluationForm(forms.Form):
    """The company's evaluation of an intern: four ratings, comments, would hire."""
    technical_skills = forms.TypedChoiceField(
        label='Technical skills', choices=RATING_CHOICES, coerce=int, widget=forms.RadioSelect)
    communication = forms.TypedChoiceField(
        label='Communication', choices=RATING_CHOICES, coerce=int, widget=forms.RadioSelect)
    punctuality = forms.TypedChoiceField(
        label='Punctuality', choices=RATING_CHOICES, coerce=int, widget=forms.RadioSelect)
    teamwork = forms.TypedChoiceField(
        label='Teamwork', choices=RATING_CHOICES, coerce=int, widget=forms.RadioSelect)
    comments = forms.CharField(
        label='Comments', max_length=4000,
        widget=forms.Textarea(attrs={'rows': 5, 'placeholder': "What did the intern do well? What could they improve?"}))
    would_hire = forms.TypedChoiceField(
        label='Would you hire this student?', choices=[('yes', 'Yes'), ('no', 'No')],
        coerce=lambda value: value == 'yes', widget=forms.RadioSelect)

    RATING_FIELDS = ('technical_skills', 'communication', 'punctuality', 'teamwork')

    def rating_fields(self):
        return [self[name] for name in self.RATING_FIELDS]
