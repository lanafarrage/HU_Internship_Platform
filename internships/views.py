from uuid import UUID
import mimetypes
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from .recommender import parse_skills, profile_text, recommend

from accounts.models import Roles
from accounts.permissions import role_required
from dashboards.models import Internship
from profiles.models import CompanyProfile, Skill, StudentProfile, StudentSkill
from . import services
from .commute import estimate_commute
from .forms import AccountNameForm, ApplicationCVForm, EvaluationForm, InterviewForm, StudentProfileForm
from .models import InternshipApplication


def get_student_profile(request):
    """The student's profile; its name always follows the login account's name."""
    user = request.user
    account_name = user.get_full_name().strip()
    profile, created = StudentProfile.objects.get_or_create(
        user=user, defaults={'full_name': account_name or user.username})
    if not created and account_name and profile.full_name != account_name:
        profile.full_name = account_name
        profile.save(update_fields=['full_name'])
    return profile


def _safe_next(request, fallback_name, *args):
    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect(fallback_name, *args)


@role_required("student")
def browse_internships(request):
    query = request.GET.get('q', '').strip()
    category = request.GET.get('category', '')
    location_filter = request.GET.get('location', '')
    sort_by = request.GET.get('sort', 'date')

    listings = Internship.objects.filter(is_open=True).select_related('company')

    if query:
        listings = listings.filter(
            Q(title__icontains=query) |
            Q(description__icontains=query) |
            Q(required_skills__icontains=query)
        )
    if category and category != 'All':
        listings = listings.filter(category=category)
    if location_filter and location_filter != 'All':
        listings = listings.filter(location__icontains=location_filter)

    listings = listings.order_by('title') if sort_by == 'name' else listings.order_by('deadline')

    get_student_profile(request)
    states = services.application_availability(request.user)
    for listing in listings:
        listing.application_state = states.get(listing.pk)
        listing.deadline_passed = listing.deadline < timezone.localdate()

    return render(request, 'internships/browse.html', {
        'listings': listings,
        'query': query,
        'selected_category': category,
        'selected_location': location_filter,
        'sort_by': sort_by,
    })


@role_required("student")
def apply_internship(request, public_id):
    listing = get_object_or_404(Internship, public_id=public_id, is_open=True)
    student = get_student_profile(request)

    if listing.deadline < timezone.localdate():
        messages.error(request, "The deadline for this internship has passed.")
        return redirect('browse_internships')

    state = services.application_availability(request.user, listing.pk).get(listing.pk)
    blocked = {
        "applied": "You have already applied for this internship.",
        "withdrawn": "You have already used your one chance to reapply.",
        "removed": "The company removed your application for this internship.",
    }
    if state in blocked:
        messages.warning(request, blocked[state])
        return redirect('my_applications')

    cv_form = ApplicationCVForm()
    if request.method == 'POST':
        cover_letter = request.POST.get('cover_letter', '').strip()
        cv_form = ApplicationCVForm(request.POST, request.FILES)
        if cv_form.is_valid():
            uploaded = cv_form.cleaned_data.get('cv')
            if not uploaded and not student.cv:
                cv_form.add_error('cv', "Please upload your CV: it is sent to the company with your application.")
            else:
                try:
                    services.submit_application(
                        request.user, listing.pk, uploaded_file=uploaded, cover_letter=cover_letter,
                        reapply=request.POST.get("attempt", state or "first") == "reapply",
                    )
                except ValidationError as error:
                    cv_form.add_error(None, error)
                else:
                    messages.success(
                        request, f"Application submitted to {listing.company.company_name or 'the company'}, "
                                 "with your CV attached.")
                    return redirect('my_applications')
        return render(request, 'internships/apply.html', apply_page_context(
            request, listing, student, cover_letter=cover_letter, cv_form=cv_form))

    return render(request, 'internships/apply.html', apply_page_context(request, listing, student))


def apply_page_context(request, listing, student, **extra):
    """Shared by the apply page and the AI draft view (which re-renders it)."""
    # The student can try another starting point (?from=...) without editing their profile.
    origin = request.GET.get('from', '').strip()[:255] or student.home_address
    context = {
        'is_reapplication': services.application_availability(request.user, listing.pk).get(listing.pk) == "reapply",
        'listing': listing,
        'student': student,
        'profile_cv_name': os.path.basename(student.cv.name) if student.cv else '',
        'company_profile': CompanyProfile.objects.filter(user=listing.company).first(),
        'cv_form': ApplicationCVForm(),
        'commute': estimate_commute(origin, listing),
        'commute_origin': origin,
        'profile_address': student.home_address,
    }
    context.update(extra)
    return context


@role_required(Roles.STUDENT)
def profile_cv(request):
    student = get_object_or_404(StudentProfile, user=request.user)
    return _cv_response(student.cv, f"CV - {student.full_name}")


@login_required
def application_cv(request, pk):
    """Open the CV sent with an application. Only the student, the company that
    owns the internship, the coordinator (and the assigned faculty supervisor) may."""
    application = get_object_or_404(
        InternshipApplication.objects.select_related('listing', 'student', 'student__user'), pk=pk)
    if not services.can_view_application_cv(request.user, application):
        raise PermissionDenied
    return _cv_response(application.cv, f"CV - {application.student.full_name}")


def _cv_response(cv, download_name):
    if not cv:
        raise Http404("No CV is available.")
    try:
        handle = cv.open("rb")
    except FileNotFoundError:
        raise Http404("The CV file is missing.")
    extension = os.path.splitext(cv.name)[1].lower()
    download_name += extension
    content_type = mimetypes.guess_type(cv.name)[0] or 'application/octet-stream'
    return FileResponse(handle, as_attachment=extension != '.pdf',
                        filename=download_name, content_type=content_type)


@role_required("student")
def recommended_internships(request):
    student = get_student_profile(request)

    skills = [ss.skill.name for ss in student.student_skills.select_related('skill')]
    states = services.application_availability(request.user)
    blocked = [pk for pk, state in states.items() if state != "reapply"]

    candidates = (
        Internship.objects.filter(is_open=True, deadline__gte=timezone.localdate())
        .exclude(pk__in=blocked)
        .select_related('company')
    )
    results = recommend(skills, profile_text(student), candidates, limit=6)
    for result in results:
        result["is_reapplication"] = states.get(result["listing"].pk) == "reapply"

    return render(request, 'internships/recommended.html', {
        'results': results,
        'has_skills': bool(skills),
    })


@role_required("student")
def my_applications(request):
    show_archived = request.GET.get('archived') == '1'
    applications = (
        services.applications_for_student(request.user, include_archived=show_archived)
        .select_related('evaluation', 'reapplication')
        .order_by('-applied_at')
    )
    if show_archived:
        applications = applications.filter(archived_by_student=True)
    states = services.application_availability(request.user)
    for application in applications:
        listing = application.listing
        application.can_reapply = (states.get(listing.pk) == "reapply" and listing.is_open
                                   and listing.deadline >= timezone.localdate())
    return render(request, 'internships/my_applications.html', {
        'applications': applications,
        'show_archived': show_archived,
        'archivable': services.ARCHIVABLE_STATUSES,
        'withdrawable': services.WITHDRAWABLE_STATUSES,
    })


@role_required(Roles.STUDENT)
@require_POST
def withdraw_application(request, pk):
    try:
        application = services.withdraw_application(request.user, pk)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"You withdrew your application to {application.listing.title}.")
    return redirect('my_applications')


@role_required(Roles.STUDENT)
@require_POST
def archive_application(request, pk):
    try:
        application = services.archive_application(request.user, pk)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Archived your application to {application.listing.title}.")
    return redirect('my_applications')


@role_required(Roles.STUDENT)
@require_POST
def unarchive_application(request, pk):
    application = services.unarchive_application(request.user, pk)
    messages.success(request, f"Unarchived your application to {application.listing.title}.")
    return redirect('my_applications')


@role_required("student")
def student_profile(request):
    profile = get_student_profile(request)
    form = StudentProfileForm(instance=profile)
    user = request.user
    name_form = AccountNameForm() if not user.get_full_name().strip() else None

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'set_name' and name_form is not None:
            # Older accounts were created without a name; let the student add it once.
            name_form = AccountNameForm(request.POST)
            if name_form.is_valid():
                user.first_name = name_form.cleaned_data['first_name']
                user.last_name = name_form.cleaned_data['last_name']
                user.save(update_fields=['first_name', 'last_name'])
                get_student_profile(request)   # copies the name onto the profile
                messages.success(request, "Your name was saved.")
                return redirect('student_profile')

        elif action == 'save_profile':
            old_cv = profile.cv.name if profile.cv else None
            form = StudentProfileForm(request.POST, request.FILES, instance=profile)
            if form.is_valid():
                form.save()
                if old_cv and old_cv != profile.cv.name:
                    profile.cv.storage.delete(old_cv)
                messages.success(request, "Profile saved.")
                return redirect('student_profile')

        elif action == 'add_skill':
            level = request.POST.get('level', '')
            if level not in ('beginner', 'intermediate', 'advanced'):
                level = ''
            names = parse_skills(request.POST.get('skill', ''))
            if not names:
                messages.error(request, "Type at least one skill.")
            for name in names:
                name = name[:80]
                skill = Skill.objects.filter(name__iexact=name).first() or Skill.objects.create(name=name)
                StudentSkill.objects.get_or_create(
                    profile=profile, skill=skill, defaults={'level': level}
                )
            if names:
                messages.success(request, "Skills updated.")
            return redirect('student_profile')

        elif action == 'remove_skill':
            skill_id = request.POST.get('skill_id', '')
            if skill_id.isdigit():
                StudentSkill.objects.filter(pk=skill_id, profile=profile).delete()
                messages.success(request, "Skill removed.")
            return redirect('student_profile')

    skills = profile.student_skills.select_related('skill').order_by('skill__name')
    return render(request, 'internships/profile.html', {
        'form': form,
        'name_form': name_form,
        'profile': profile,
        'skills': skills,
        'cv_name': os.path.basename(profile.cv.name) if profile.cv else '',
    })

STATUS_FILTERS = ("Pending", "Interview", "Accepted", "Rejected", "Withdrawn")


def score_applicants(listing, applications):
    """Rank applications by how many of the listing's required skills they have
    (plain skill matching, no AI)."""
    required = parse_skills(listing.required_skills)
    rows = []
    for application in applications:
        alignment = services.skill_alignment(application.student, listing)
        application.alignment = alignment
        rows.append({
            'application': application,
            'name': application.student.full_name,
            'score': alignment['score'],
            'matched': alignment['matched'],
            'missing': alignment['missing'],
        })
    # Highest score first; "no score" last; ties go to whoever applied first
    rows.sort(key=lambda r: (
        r['score'] is None,
        -(r['score'] or 0),
        r['application'].applied_at,
    ))
    return required, rows


def _interview_form_for(application):
    initial = {}
    if application.has_interview:
        initial = {
            'interview_at': timezone.localtime(application.interview_at),
            'interview_mode': application.interview_mode,
            'interview_location': application.interview_location,
            'interview_notes': application.interview_notes,
        }
    return InterviewForm(initial=initial, prefix=f"iv{application.pk}")


@role_required(Roles.COMPANY_REP)
def listing_applicants(request, public_id):
    # company=request.user: a company can only open its own listings
    listing = get_object_or_404(Internship, public_id=public_id, company=request.user, removed_at__isnull=True)
    applications = (
        InternshipApplication.objects.filter(listing=listing).exclude(status=services.REMOVED)
        .select_related('student', 'student__user', 'listing', 'evaluation')
        .prefetch_related('student__student_skills__skill')
    )
    required, rows = score_applicants(listing, applications)
    for row in rows:
        row['interview_form'] = _interview_form_for(row['application'])

    counts = {s: 0 for s in STATUS_FILTERS}
    for row in rows:
        counts[row['application'].status] = counts.get(row['application'].status, 0) + 1

    status = request.GET.get('status', '')
    if status in STATUS_FILTERS:
        rows = [r for r in rows if r['application'].status == status]

    return render(request, 'internships/applicants.html', {
        'page_title': f"Applicants: {listing.title}",
        'listing': listing,
        'rows': rows,
        'required': required,
        'status': status,
        'filters': [{'name': s, 'count': counts[s]} for s in STATUS_FILTERS],
        'total': sum(counts.values()),
    })


@role_required(Roles.COMPANY_REP)
def company_applications(request):
    """Every application to this company's internships, across all its listings (STH-45)."""
    applications = services.applications_for_company(request.user).order_by('-applied_at')
    listings = Internship.objects.filter(company=request.user, removed_at__isnull=True).order_by('title')

    status = request.GET.get('status', '')
    if status in STATUS_FILTERS:
        applications = applications.filter(status=status)
    try:
        listing_id = UUID(request.GET.get('listing', ''))
    except ValueError:
        listing_id = None
    if listing_id is not None:
        applications = applications.filter(listing__public_id=listing_id)

    applications = services.with_alignment(applications.select_related('evaluation'))
    for application in applications:
        application.interview_form = _interview_form_for(application)

    return render(request, 'internships/company_applications.html', {
        'applications': applications,
        'listings': listings,
        'status': status,
        'listing_id': listing_id,
        'statuses': STATUS_FILTERS,
        'company_statuses': InternshipApplication.COMPANY_STATUSES,
    })


@role_required(Roles.COMPANY_REP)
@require_POST
def update_application_status(request, pk):
    new_status = request.POST.get('status')
    try:
        # The service checks listing ownership: only the owning company can change a status.
        application = services.change_application_status(request.user, pk, new_status)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        application = None
    else:
        note = (" The internship coordinator now has to approve the placement."
                if new_status == "Accepted" else "")
        messages.success(
            request, f"{application.student.full_name} marked as {new_status.lower()}.{note}")

    if application is None:
        application = get_object_or_404(InternshipApplication, pk=pk, listing__company=request.user)
    return _safe_next(request, 'listing_applicants', application.listing.public_id)


@role_required(Roles.COMPANY_REP)
@require_POST
def schedule_interview(request, pk):
    """Book or move an interview slot before deciding on an applicant."""
    application = get_object_or_404(InternshipApplication, pk=pk, listing__company=request.user)
    form = InterviewForm(request.POST, prefix=f"iv{pk}")
    if not form.is_valid():
        errors = [e for field_errors in form.errors.values() for e in field_errors]
        messages.error(request, "Interview not scheduled: " + " ".join(errors))
    else:
        data = form.cleaned_data
        rescheduled = application.has_interview
        try:
            application = services.schedule_interview(
                request.user, pk, data['interview_at'], data['interview_mode'],
                data['interview_location'], data['interview_notes'])
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            when = timezone.localtime(application.interview_at).strftime("%a %d %b %Y, %H:%M")
            messages.success(
                request, f"Interview with {application.student.full_name} "
                         f"{'moved to' if rescheduled else 'scheduled for'} {when}. "
                         "The student can see it on their applications page.")
    return _safe_next(request, 'listing_applicants', application.listing.public_id)


@role_required(Roles.COMPANY_REP)
def evaluate_placement(request, pk):
    """The company evaluates an intern on one of its own approved placements, once."""
    application = get_object_or_404(
        InternshipApplication.objects.select_related('listing', 'student', 'student__user', 'evaluation'),
        pk=pk, listing__company=request.user)
    if application.evaluation_or_none:
        messages.info(request, "You already evaluated this intern. An evaluation can't be changed.")
        return redirect('placement_evaluation', pk)
    if not services.can_evaluate(request.user, application):
        messages.error(request, "You can evaluate an intern once the coordinator has approved the placement.")
        return redirect('listing_applicants', application.listing.public_id)

    form = EvaluationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            services.submit_evaluation(request.user, pk, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
        else:
            messages.success(
                request, f"Evaluation of {application.student.full_name} submitted. "
                         "The internship coordinator can now complete the placement.")
            return redirect('placement_evaluation', pk)
    return render(request, 'internships/evaluation_form.html', {'a': application, 'form': form})


@role_required(Roles.STUDENT, Roles.COMPANY_REP, Roles.COORDINATOR)
def placement_evaluation(request, pk):
    """Read the company's evaluation of a placement: the company that wrote it,
    the coordinator, or the student once the placement is completed."""
    evaluation = services.evaluation_visible_to(request.user, pk)
    if evaluation is None:
        raise Http404("No evaluation to show.")
    return render(request, 'internships/evaluation_detail.html', {
        'evaluation': evaluation, 'a': evaluation.application})
