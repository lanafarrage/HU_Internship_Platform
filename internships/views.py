from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from .recommender import parse_skills, profile_text, recommend, skill_match

from accounts.models import Roles
from accounts.permissions import role_required
from dashboards.models import Internship
from profiles.models import Skill, StudentProfile, StudentSkill
from . import services
from .commute import estimate_commute
from .forms import StudentProfileForm
from .models import InternshipApplication


def get_student_profile(request):
    profile, _ = StudentProfile.objects.get_or_create(
        user=request.user,
        defaults={'full_name': request.user.get_full_name() or request.user.username},
    )
    return profile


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

    student = get_student_profile(request)
    applied_ids = set(
        InternshipApplication.objects.filter(student=student).values_list('listing_id', flat=True)
    )

    return render(request, 'internships/browse.html', {
        'listings': listings,
        'applied_ids': applied_ids,
        'query': query,
        'selected_category': category,
        'selected_location': location_filter,
        'sort_by': sort_by,
    })


@role_required("student")
def apply_internship(request, pk):
    listing = get_object_or_404(Internship, pk=pk, is_open=True)
    student = get_student_profile(request)

    if listing.deadline < timezone.localdate():
        messages.error(request, "The deadline for this internship has passed.")
        return redirect('browse_internships')

    if request.method == 'POST':
        cover_letter = request.POST.get('cover_letter', '').strip()

        if InternshipApplication.objects.filter(listing=listing, student=student).exists():
            messages.warning(request, "You have already applied for this internship.")
        else:
            InternshipApplication.objects.create(
                listing=listing, student=student, cover_letter=cover_letter
            )
            messages.success(request, "Application submitted successfully!")
        return redirect('browse_internships')

    return render(request, 'internships/apply.html', apply_page_context(request, listing, student))


def apply_page_context(request, listing, student, **extra):
    """Shared by the apply page and the AI draft view (which re-renders it)."""
    # The student can try another starting point (?from=...) without editing their profile.
    origin = request.GET.get('from', '').strip()[:255] or student.home_address
    context = {
        'listing': listing,
        'commute': estimate_commute(origin, listing),
        'commute_origin': origin,
        'profile_address': student.home_address,
    }
    context.update(extra)
    return context


@role_required("student")
def recommended_internships(request):
    student = get_student_profile(request)

    skills = [ss.skill.name for ss in student.student_skills.select_related('skill')]
    applied_ids = InternshipApplication.objects.filter(student=student).values_list('listing_id', flat=True)

    candidates = (
        Internship.objects.filter(is_open=True, deadline__gte=timezone.localdate())
        .exclude(id__in=applied_ids)
        .select_related('company')
    )
    results = recommend(skills, profile_text(student), candidates, limit=6)

    return render(request, 'internships/recommended.html', {
        'results': results,
        'has_skills': bool(skills),
    })


@role_required("student")
def my_applications(request):
    show_archived = request.GET.get('archived') == '1'
    applications = (
        services.applications_for_student(request.user, include_archived=show_archived)
        .select_related('placement')
        .order_by('-applied_at')
    )
    if show_archived:
        applications = applications.filter(archived_by_student=True)
    return render(request, 'internships/my_applications.html', {
        'applications': applications,
        'show_archived': show_archived,
        'archivable': services.ARCHIVABLE_STATUSES,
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


@role_required("student")
def student_profile(request):
    profile = get_student_profile(request)
    form = StudentProfileForm(instance=profile)

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'save_profile':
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
        'profile': profile,
        'skills': skills,
    })

STATUS_FILTERS = ("Pending", "Accepted", "Rejected", "Withdrawn")


def score_applicants(listing, applications):
    """Rank applications by how many of the listing's required skills they have
    (plain skill matching, no AI)."""
    required = parse_skills(listing.required_skills)
    rows = []
    for application in applications:
        skills = [ss.skill.name for ss in application.student.student_skills.all()]
        matched, missing = skill_match(skills, required)
        score = round(100 * len(matched) / len(required)) if required else None
        rows.append({
            'application': application,
            'name': application.student.full_name,
            'score': score,
            'matched': matched,
            'missing': missing,
        })
    # Highest score first; "no score" last; ties go to whoever applied first
    rows.sort(key=lambda r: (
        r['score'] is None,
        -(r['score'] or 0),
        r['application'].applied_at,
    ))
    return required, rows


@role_required(Roles.COMPANY_REP)
def listing_applicants(request, pk):
    # company=request.user: a company can only open its own listings
    listing = get_object_or_404(Internship, pk=pk, company=request.user)
    applications = (
        InternshipApplication.objects.filter(listing=listing)
        .select_related('student')
        .prefetch_related('student__student_skills__skill')
    )
    required, rows = score_applicants(listing, applications)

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
    listings = Internship.objects.filter(company=request.user).order_by('title')

    status = request.GET.get('status', '')
    if status in STATUS_FILTERS:
        applications = applications.filter(status=status)
    listing_id = request.GET.get('listing', '')
    if listing_id.isdigit():
        applications = applications.filter(listing_id=int(listing_id))

    return render(request, 'internships/company_applications.html', {
        'applications': applications,
        'listings': listings,
        'status': status,
        'listing_id': int(listing_id) if listing_id.isdigit() else None,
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
        note = " A placement was proposed to the internship coordinator." if new_status == "Accepted" else ""
        messages.success(
            request, f"{application.student.full_name} marked as {new_status.lower()}.{note}")

    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    if application is None:
        application = get_object_or_404(InternshipApplication, pk=pk, listing__company=request.user)
    return redirect('listing_applicants', pk=application.listing_id)
