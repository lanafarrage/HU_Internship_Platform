"""Scoped record changes the AI may *propose* (business-logic layer).

Flow:
  1. The AI turns a request ("reject the 3 latest applicants for the front end
     role, it's full") into an action kind + parameters.
  2. propose() resolves the exact records with ORM queries filtered by the
     user's ownership, and saves an AIAction. Nothing is changed yet.
  3. The user sees the preview and clicks Confirm.
  4. confirm() re-checks role, ownership, expiry and each record's current
     state, then makes the change through the normal service functions.

The AI never chooses records directly: whatever it suggests is re-filtered here.
"""
import re
from dataclasses import dataclass
from typing import Callable

from django.core.exceptions import PermissionDenied, ValidationError
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import Roles
from accounts.permissions import require_role
from coordinator import selectors as placement_selectors, services as placement_services
from dashboards.models import Internship
from internships import services as application_services
from internships.commute import geocode, haversine_km
from internships.models import InternshipApplication
from internships.recommender import profile_text, recommend
from profiles.models import StudentProfile

from .models import AIAction
from . import undo_actions

Kind = AIAction.Kind
MAX_TARGETS = 50


def validate_count(value):
    if isinstance(value, int) and not isinstance(value, bool):
        count = value
    elif isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 3:
        count = int(value)
    else:
        count = 0
    if not 1 <= count <= MAX_TARGETS:
        raise ValidationError(f"Choose a count between 1 and {MAX_TARGETS}.")
    return count


@dataclass
class ActionSpec:
    role: str
    resolve: Callable          # (user, params) -> records to target (raises ValidationError if none)
    load: Callable             # (user, ids) -> queryset of those records still owned and still valid
    describe: Callable         # (record) -> dict(title, detail, status)
    execute: Callable          # (user, ids, params) -> result message


# ---------------- Company: reject applicants ----------------

def _own_listing(user, params):
    listing = Internship.objects.filter(pk=params.get("internship_id"), company=user, removed_at__isnull=True).first()
    if listing is None:
        raise ValidationError("That internship isn't one of your listings.")
    return listing


def _resolve_reject(user, params):
    listing = _own_listing(user, params)
    pending = (InternshipApplication.objects
               .filter(listing=listing, status__in=["Pending", "Interview"], placement_status=InternshipApplication.PLACEMENT_PENDING)
               .select_related("student", "listing")
               .order_by("-applied_at", "-pk"))
    ids = params.get("application_ids")
    count = params.get("count")
    if ids:
        pending = pending.filter(pk__in=ids)
    records = list(pending[:count] if count and not ids else pending)
    if ids and len(records) != len(set(ids)):
        raise ValidationError("Some selected applicants are no longer eligible.")
    if not records:
        raise ValidationError(f"“{listing.title}” has no pending or interviewing applicants to reject.")
    return records


def _describe_application_for_company(application):
    return {
        "title": application.student.full_name,
        "detail": f"{application.listing.title} · applied {application.applied_at:%b %d, %Y %H:%M}",
        "status": application.status,
    }


def _load_reject(user, ids):
    return (InternshipApplication.objects
            .filter(pk__in=ids, listing__company=user, listing__removed_at__isnull=True, status__in=["Pending", "Interview"], placement_status=InternshipApplication.PLACEMENT_PENDING)
            .select_related("student", "listing")
            .order_by("-applied_at"))


def _execute_reject(user, ids, params):
    done = 0
    for pk in _load_reject(user, ids).select_for_update().values_list("pk", flat=True):
        application_services.change_application_status(user, pk, "Rejected")
        done += 1
    skipped = len(ids) - done
    message = f"Rejected {done} applicant{'s' if done != 1 else ''}."
    if skipped:
        message += f" {skipped} skipped because their status changed since the preview."
    return message


# ---------------- Company: close (archive) a listing ----------------

def _company_listing_matches(listings, params):
    keyword = params.get("listing_keyword", "")
    if not keyword:
        return listings
    match = Q(title__icontains=keyword) | Q(category__iexact=keyword)
    if keyword.casefold() in {"backend", "back end", "back-end"}:
        match |= Q(title__icontains="backend") | Q(title__icontains="back end") | Q(title__icontains="back-end")
    return listings.filter(match)


def _matching_owned_listings(user, params):
    return _company_listing_matches(
        Internship.objects.filter(company=user, removed_at__isnull=True), params).order_by("pk")


def _resolve_close(user, params):
    if "listing_keyword" in params:
        records = list(_matching_owned_listings(user, params).filter(is_open=True))
        if not records:
            raise ValidationError("None of your open listings match that name or category.")
        return records
    listing = _own_listing(user, params)
    if not listing.is_open:
        raise ValidationError(f"“{listing.title}” is already closed.")
    return [listing]


def _load_close(user, ids):
    return Internship.objects.filter(pk__in=ids, company=user, is_open=True, removed_at__isnull=True)


def _load_reopen(user, ids):
    return Internship.objects.filter(
        pk__in=ids, company=user, is_open=False, removed_at__isnull=True, deadline__gte=timezone.localdate())


def _resolve_reopen(user, params):
    if "listing_keyword" in params:
        matching_ids = _matching_owned_listings(user, params).values("pk")
        records = list(_load_reopen(user, matching_ids).order_by("pk"))
        if not records:
            raise ValidationError("No matching closed listings have a current application deadline.")
        return records
    listing = _own_listing(user, params)
    if not _load_reopen(user, [listing.pk]).exists():
        raise ValidationError("Choose a closed listing with a current application deadline.")
    return [listing]


def _execute_reopen(user, ids, params):
    reopened = _company_listing_matches(_load_reopen(user, ids), params).update(
        is_open=True, updated_at=timezone.now())
    if "listing_keyword" in params:
        return f"Reopened {reopened} of {len(ids)} previewed listings."
    return "Listing reopened." if reopened else "The listing is no longer eligible to reopen."


def _describe_listing(listing):
    return {
        "title": listing.title,
        "detail": f"{listing.location} · deadline {listing.deadline:%b %d, %Y} · "
                  f"{listing.applications.count()} applications",
        "status": "Open" if listing.is_open else "Closed",
    }


def _execute_close(user, ids, params):
    closed = _company_listing_matches(_load_close(user, ids), params).update(
        is_open=False, updated_at=timezone.now())
    if "listing_keyword" in params:
        return f"Closed {closed} of {len(ids)} previewed listings."
    return "Listing closed: students can no longer apply." if closed else "The listing was already closed."


# ---------------- Student: withdraw / archive own applications ----------------

def _student_apps(statuses):
    def load(user, ids):
        records = (InternshipApplication.objects
                   .filter(student__user=user, status__in=statuses, archived_by_student=False)
                .select_related("listing", "listing__company")
                .order_by("-applied_at", "-pk"))
        return records if ids is None else records.filter(pk__in=ids)

    def resolve(user, params):
        ids = [i for i in params.get("application_ids", []) if isinstance(i, int)][:MAX_TARGETS]
        records = list(load(user, None if params.get("all") else ids))
        if not records:
            raise ValidationError("None of your applications can be changed that way.")
        return records
    return resolve, load


def _describe_application_for_student(application):
    company = application.listing.company
    return {
        "title": application.listing.title,
        "detail": f"{company.company_name or company.username} · applied {application.applied_at:%b %d, %Y}",
        "status": application.status,
    }


def _run_each(function, label, capture_created=False):
    def execute(user, ids, params):
        changed = []
        retries = set(params.get("reapply_ids", []))
        for pk in ids:
            try:
                application = function(user, pk, reapply=pk in retries) if capture_created else function(user, pk)
                changed.append(application.pk)
            except (ValidationError, PermissionDenied):
                pass          # state changed since the preview: skip it
        done = len(changed)
        skipped = len(ids) - done
        message = f"{label} {done} application{'s' if done != 1 else ''}."
        if skipped:
            message += f" {skipped} skipped because they changed since the preview."
        if capture_created:
            return message, changed
        return message
    return execute


_withdraw_resolve, _withdraw_load = _student_apps(application_services.WITHDRAWABLE_STATUSES)
_archive_resolve, _archive_load = _student_apps(list(application_services.ARCHIVABLE_STATUSES))

def _deletable_listings(user, ids):
    return application_services.removable_internships(user).filter(pk__in=ids)


def _resolve_delete_listing(user, params):
    if "listing_keyword" in params:
        matching_ids = _matching_owned_listings(user, params).values("pk")
        records = list(_deletable_listings(user, matching_ids).order_by("pk").prefetch_related("applications"))
        if not records:
            raise ValidationError("No matching listings can be removed. Listings with placement records are protected.")
        params["cascade_ids_by_listing"] = {
            str(listing.pk): sorted(application.pk for application in listing.applications.all())
            for listing in records
        }
        return records

    listing = _own_listing(user, params)
    if not _deletable_listings(user, [listing.pk]).exists():
        raise ValidationError(application_services.PROTECTED_LISTING_MESSAGE)
    params["cascade_ids"] = list(listing.applications.order_by("pk").values_list("pk", flat=True))
    return [listing]


def _execute_delete_listing(user, ids, params):
    if "cascade_ids_by_listing" in params:
        eligible = list(_company_listing_matches(_deletable_listings(user, ids), params)
                        .order_by("pk").values_list("pk", flat=True))
        if eligible != sorted(ids):
            raise ValidationError("A listing changed or is now protected. Ask again to review the updated removal.")
        for pk in eligible:
            application_services.remove_internship(
                user, pk, expected_application_ids=params["cascade_ids_by_listing"][str(pk)])
        return f"Removed {len(eligible)} listings. Undo is available in AI action history."

    application_services.remove_internship(user, ids[0], expected_application_ids=params["cascade_ids"])
    return "Internship listing removed. Undo is available in AI action history."


def _company_targets(statuses, allow_company_wide=False):
    def load(user, ids):
        candidates = (InternshipApplication.objects
                      .filter(pk__in=ids, listing__company=user, listing__removed_at__isnull=True,
                              status__in=statuses, placement_status=InternshipApplication.PLACEMENT_PENDING)
                      .select_related("student", "listing"))
        if allow_company_wide:
            candidates = candidates.filter(evaluation__isnull=True, placement__isnull=True)
        return candidates

    def resolve(user, params):
        candidates = (application_services.applications_for_company(user)
                      .filter(status__in=statuses, placement_status=InternshipApplication.PLACEMENT_PENDING)
                      .order_by("-applied_at", "-pk"))
        if params.get("internship_id") is not None or not allow_company_wide:
            listing = _own_listing(user, params)
            candidates = candidates.filter(listing=listing)
        if allow_company_wide:
            candidates = candidates.filter(evaluation__isnull=True, placement__isnull=True)
        if params.get("application_ids"):
            candidates = candidates.filter(pk__in=params["application_ids"])
        elif params.get("count"):
            candidates = candidates[:params["count"]]
        else:
            raise ValidationError("Specify the applicants by name or say how many of the latest applicants to use.")
        records = list(candidates)
        if not records:
            raise ValidationError("No eligible applicants matched your request.")
        if params.get("application_ids") and len(records) != len(set(params["application_ids"])):
            raise ValidationError("Some selected applicants are no longer eligible. Review the listing and try again.")
        return records

    return resolve, load


def _delete_applications(user, ids, params):
    locked_ids = list(InternshipApplication.objects.select_for_update()
                      .filter(pk__in=ids, listing__company=user).order_by("pk").values_list("pk", flat=True))
    done = _delete_load(user, locked_ids).update(
        status=application_services.REMOVED, status_updated_at=timezone.now())
    return f"Removed {done} of {len(ids)} selected applications."


def _decision_candidates(user):
    return application_services.applications_for_company(user).filter(
        status__in=["Pending", "Interview"], placement_status=InternshipApplication.PLACEMENT_PENDING,
        evaluation__isnull=True, placement__isnull=True,
    )


def _load_decisions(user, ids):
    return _decision_candidates(user).filter(pk__in=ids)


def _decision_state(application):
    return [application.listing_id, application.status,
            application.status_updated_at.isoformat() if application.status_updated_at else None]


def _resolve_decisions(user, params):
    count = validate_count(params["count"])
    candidates = _decision_candidates(user).order_by("-applied_at", "-pk")
    if params.get("internship_id") is not None:
        candidates = candidates.filter(listing=_own_listing(user, params))
    records = list(candidates)
    scores = {}
    if params["selection"] == "skill":
        for record in records:
            scores[record.pk] = application_services.skill_alignment(record.student, record.listing)["score"]
        records = [record for record in records if scores[record.pk] is not None]
        records.sort(key=lambda record: -scores[record.pk])
    if not records:
        raise ValidationError("No eligible applicants matched. Skill-based decisions require a listing with required skills.")

    if not params.get("reject_remaining"):
        records = records[:count]
    params["decisions"] = {
        str(record.pk): "Accepted" if position < count else "Rejected"
        for position, record in enumerate(records)
    }
    params["decision_states"] = {str(record.pk): _decision_state(record) for record in records}
    params["preview_details"] = (
        {str(record.pk): f" | {scores[record.pk]}% skill match" for record in records} if scores else {}
    )
    return records


def _decisions_are_current(records, params):
    return {str(record.pk): _decision_state(record) for record in records} == params["decision_states"]


def _execute_decisions(user, ids, params):
    # Lock the exact previewed rows, then re-read their eligibility for the whole plan.
    list(InternshipApplication.objects.filter(pk__in=ids, listing__company=user)
         .order_by("pk").select_for_update(of=("self",)).values_list("pk", flat=True))
    if not _decisions_are_current(_load_decisions(user, ids), params):
        raise ValidationError("Applicants changed since the preview. Ask again to review the updated plan.")
    decisions = params["decisions"]
    for pk in ids:
        application_services.change_application_status(user, pk, decisions[str(pk)])
    accepted = list(decisions.values()).count("Accepted")
    return f"Accepted {accepted} and rejected {len(ids) - accepted} applications."


def _set_status(load, status):
    def execute(user, ids, params):
        eligible = load(user, ids).select_for_update().values_list("pk", flat=True)
        for pk in eligible:
            application_services.change_application_status(user, pk, status)
        return f"Changed {len(eligible)} of {len(ids)} selected applications to {status}."
    return execute


def _eligible_listings(user, states=None):
    if states is None:
        states = application_services.application_availability(user)
    blocked = [pk for pk, state in states.items() if state != "reapply"]
    return (Internship.objects.filter(is_open=True, deadline__gte=timezone.localdate())
            .exclude(pk__in=blocked)
            .select_related("company").order_by("deadline", "pk"))


def _load_apply(user, ids):
    if not StudentProfile.objects.filter(user=user, cv__isnull=False).exclude(cv="").exists():
        return Internship.objects.none()
    return _eligible_listings(user).filter(pk__in=ids)


def _filter_matching_listings(listings, params):
    category = params.get("category")
    if category:
        categories = {name.casefold(): name for name, _ in Internship.CATEGORY_CHOICES}
        if category.casefold() not in categories:
            raise ValidationError("Choose a category shown on Browse Internships.")
        listings = listings.filter(category=categories[category.casefold()])
    if params.get("location"):
        listings = listings.filter(location__icontains=params["location"])
    if params.get("company"):
        listings = listings.filter(company__company_name__icontains=params["company"])
    if params.get("keyword"):
        keyword = params["keyword"]
        listings = listings.filter(Q(title__icontains=keyword) | Q(description__icontains=keyword)
                                   | Q(required_skills__icontains=keyword))
    return listings


MATCH_FILTERS = ("category", "location", "company", "keyword")


def _submit_matching(user, ids, params):
    execute = _run_each(application_services.submit_application, "Submitted", capture_created=True)
    if not any(params.get(key) for key in MATCH_FILTERS):
        return execute(user, ids, params)
    matched = set(_filter_matching_listings(Internship.objects.filter(pk__in=ids), params)
                  .order_by("pk").select_for_update(of=("self",)).values_list("pk", flat=True))
    result, created = execute(user, [pk for pk in ids if pk in matched], params)
    skipped = len(ids) - len(matched)
    if skipped:
        result += f" {skipped} skipped because their listings no longer match the request."
    return result, created


def _apply_targets(by_distance=False, matching=False):
    def resolve(user, params):
        profile = StudentProfile.objects.filter(user=user).prefetch_related("student_skills__skill").first()
        if not profile or not profile.cv:
            raise ValidationError("Upload a CV to your profile before asking the agent to apply.")
        states = application_services.application_availability(user)
        listings = _filter_matching_listings(_eligible_listings(user, states), params)
        count = params.get("count", 3)
        details = {}
        if matching:
            limit = params.get("count")
            records = list(listings[:limit] if limit else listings)
            details = {str(record.pk): "" for record in records}
        elif by_distance:
            if not profile.home_address.strip() or not settings.MAPS_ENABLED:
                raise ValidationError("Add your home address to your profile and make sure commute estimates are available.")
            origin = geocode(profile.home_address.strip())
            if origin is None:
                raise ValidationError("Your profile address could not be located on the map.")
            destinations = {}
            distances = []
            for listing in listings:
                address = listing.commute_address
                if listing.is_remote or not address:
                    continue
                if address not in destinations:
                    destinations[address] = geocode(address)
                if destinations[address] is not None:
                    distance = haversine_km(origin, destinations[address])
                    distances.append((distance, listing.pk, listing))
            selected = sorted(distances)[:count]
            records = [listing for _, _, listing in selected]
            details = {str(pk): f" | {distance:.1f} km straight-line distance" for distance, pk, _ in selected}
        else:
            skills = [entry.skill.name for entry in profile.student_skills.all()]
            results = recommend(skills, profile_text(profile), listings, limit=count)
            records = [row["listing"] for row in results]
            details = {str(row["listing"].pk): f" | {row['score']}% fit score" for row in results}
        if not records:
            raise ValidationError("No eligible internships matched. Check your profile or try another request.")
        retries = [listing.pk for listing in records if states.get(listing.pk) == "reapply"]
        for pk in retries:
            details[str(pk)] += " | Uses your one reapplication for this internship"
        params["reapply_ids"] = retries
        params["preview_details"] = details
        params["cv_name"] = profile.cv.name
        return records
    return resolve


def _describe_application_listing(listing):
    return {
        "title": listing.title,
        "detail": f"{listing.company.company_name or listing.company.username} | {listing.location}",
        "status": "Open",
    }


_delete_resolve, _delete_load = _company_targets(["Pending", "Interview", "Rejected"], allow_company_wide=True)
_accept_resolve, _accept_load = _company_targets(["Pending", "Interview"])
_reset_resolve, _reset_load = _company_targets(["Interview", "Rejected"])

def _approval_listings(keyword):
    listings = Internship.objects.filter(removed_at__isnull=True)
    exact = listings.filter(title__iexact=keyword)
    if exact.exists():
        return exact
    keyword = re.sub(r"\s+internships?$", "", keyword, flags=re.IGNORECASE)
    category = next((name for name, _ in Internship.CATEGORY_CHOICES if name.casefold() == keyword.casefold()), None)
    if category:
        return listings.filter(category=category)
    return listings.filter(title__icontains=keyword)


def _load_approvals(user, ids):
    require_role(user, Roles.COORDINATOR)
    return placement_selectors.pending_placements().filter(pk__in=ids, listing__removed_at__isnull=True)


def _resolve_approvals(user, params):
    require_role(user, Roles.COORDINATOR)
    listings = _approval_listings(params["listing_keyword"])
    records = list(placement_selectors.pending_placements().filter(listing__in=listings)
                   .order_by("-applied_at", "-pk"))
    if not records:
        raise ValidationError("No company-accepted placements are awaiting approval for that listing or category.")
    details = {}
    if params.get("count") is not None:
        scores = {}
        for record in records:
            score = application_services.skill_alignment(record.student, record.listing)["score"]
            if score is not None:
                scores[record.pk] = score
        records = sorted((r for r in records if r.pk in scores), key=lambda r: -scores[r.pk])[:params["count"]]
        if not records:
            raise ValidationError("The matching placements need listed required skills before they can be ranked.")
        details = {str(record.pk): f" | {scores[record.pk]}% skill match" for record in records}

    for pk, other in placement_selectors.placed_elsewhere(records).items():
        if other:
            details[str(pk)] = details.get(str(pk), "") + " | Student already has a placement"
    params["preview_details"] = details
    return records


def _execute_approvals(user, ids, params):
    list(InternshipApplication.objects.filter(pk__in=ids).order_by("pk")
         .select_for_update(of=("self",)).values_list("pk", flat=True))
    eligible = _load_approvals(user, ids).filter(listing__in=_approval_listings(params["listing_keyword"]))
    if set(eligible.values_list("pk", flat=True)) != set(ids):
        raise ValidationError("One or more placements changed since the preview. Ask again to review the updated approval.")
    for pk in ids:
        placement_services.approve_placement(user, pk)
    return f"Approved {len(ids)} placement{'s' if len(ids) != 1 else ''}."


def _describe_approval(application):
    row = _describe_application_for_company(application)
    company = application.listing.company
    row.update(status="Awaiting approval", detail=f"{application.listing.title} | {company.company_name or company.username}")
    return row


SPECS = {
    Kind.APPROVE_PLACEMENTS: ActionSpec(
        Roles.COORDINATOR, _resolve_approvals, _load_approvals, _describe_approval, _execute_approvals),

    Kind.DECIDE_APPLICANTS: ActionSpec(
        Roles.COMPANY_REP, _resolve_decisions, _load_decisions, _describe_application_for_company, _execute_decisions),
    Kind.ACCEPT_APPLICANTS: ActionSpec(
        Roles.COMPANY_REP, _accept_resolve, _accept_load, _describe_application_for_company,
        _set_status(_accept_load, "Accepted")),
    Kind.RESET_APPLICANTS: ActionSpec(
        Roles.COMPANY_REP, _reset_resolve, _reset_load, _describe_application_for_company,
        _set_status(_reset_load, "Pending")),
    Kind.DELETE_APPLICANTS: ActionSpec(
        Roles.COMPANY_REP, _delete_resolve, _delete_load, _describe_application_for_company, _delete_applications),
    Kind.DELETE_LISTING: ActionSpec(
        Roles.COMPANY_REP, _resolve_delete_listing, _deletable_listings, _describe_listing, _execute_delete_listing),
    Kind.APPLY_MATCHING: ActionSpec(
        Roles.STUDENT, _apply_targets(matching=True), _load_apply, _describe_application_listing, _submit_matching),
    Kind.APPLY_BEST: ActionSpec(
        Roles.STUDENT, _apply_targets(False), _load_apply, _describe_application_listing,
        _submit_matching),
    Kind.APPLY_NEAREST: ActionSpec(
        Roles.STUDENT, _apply_targets(True), _load_apply, _describe_application_listing,
        _submit_matching),
    Kind.REJECT_APPLICANTS: ActionSpec(
        Roles.COMPANY_REP, _resolve_reject, _load_reject,
        _describe_application_for_company, _execute_reject),
    Kind.REOPEN_LISTING: ActionSpec(
        Roles.COMPANY_REP, _resolve_reopen, _load_reopen, _describe_listing, _execute_reopen),
    Kind.CLOSE_LISTING: ActionSpec(
        Roles.COMPANY_REP, _resolve_close, _load_close, _describe_listing, _execute_close),
    Kind.WITHDRAW_APPLICATIONS: ActionSpec(
        Roles.STUDENT, _withdraw_resolve, _withdraw_load, _describe_application_for_student,
        _run_each(application_services.withdraw_application, "Withdrew")),
    Kind.ARCHIVE_APPLICATIONS: ActionSpec(
        Roles.STUDENT, _archive_resolve, _archive_load, _describe_application_for_student,
        _run_each(application_services.archive_application, "Archived")),
}


# ---------------- Public API ----------------

def propose(user, kind, instruction, params, explanation=""):
    """Save a proposal and its exact targets. Changes nothing."""
    spec = SPECS.get(kind)
    if spec is None:
        raise ValidationError("That action isn't supported.")
    require_role(user, spec.role)
    records = spec.resolve(user, params)
    return AIAction.objects.create(
        user=user, kind=kind, instruction=instruction[:1000], explanation=explanation[:1000],
        params=params, target_ids=[r.pk for r in records])


def preview_rows(action):
    """The exact records this action would change, re-read now: only ones the
    user still owns and that are still in a state the action applies to."""
    if action.status != AIAction.Status.PROPOSED:
        return []
    spec = SPECS[action.kind]
    require_role(action.user, spec.role)
    eligible = spec.load(action.user, action.target_ids)
    if action.kind == Kind.APPROVE_PLACEMENTS:
        eligible = eligible.filter(listing__in=_approval_listings(action.params["listing_keyword"]))
    if "listing_keyword" in action.params and action.kind in undo_actions.LISTING_CHANGES:
        eligible = _company_listing_matches(eligible, action.params)
    if action.kind in undo_actions.SUBMISSIONS:
        eligible = _filter_matching_listings(eligible, action.params)
    records = {record.pk: record for record in eligible}
    if action.kind == Kind.APPROVE_PLACEMENTS and len(records) != len(action.target_ids):
        return []
    if action.kind == Kind.DECIDE_APPLICANTS and not _decisions_are_current(records.values(), action.params):
        return []
    if action.kind in undo_actions.SUBMISSIONS:
        states = application_services.application_availability(action.user)
        retries = set(action.params.get("reapply_ids", []))
        records = {pk: listing for pk, listing in records.items()
                   if (pk in retries) == (states.get(pk) == "reapply")}
    rows = []
    for pk in action.target_ids:
        if pk in records:
            row = spec.describe(records[pk])
            row["detail"] += action.params.get("preview_details", {}).get(str(pk), "")
            if action.kind == Kind.DECIDE_APPLICANTS:
                row["next_status"] = action.params["decisions"][str(pk)]
            elif action.kind == Kind.APPROVE_PLACEMENTS:
                row["next_status"] = "Approved"
            rows.append(row)
    return rows


def get_own_action(user, action_id):
    action = AIAction.objects.filter(pk=action_id, user=user).first()
    if action is None:
        raise PermissionDenied("This action isn't yours.")
    return action


@transaction.atomic
def confirm(user, action_id):
    action = AIAction.objects.select_for_update().filter(pk=action_id, user=user).first()
    if action is None:
        raise PermissionDenied("This action isn't yours.")
    if action.status != AIAction.Status.PROPOSED:
        raise ValidationError(f"This action is already {action.get_status_display().lower()}.")
    if action.is_expired:
        raise ValidationError("This proposal expired. Please ask again.")

    spec = SPECS[action.kind]
    require_role(user, spec.role)
    if action.kind in undo_actions.SUBMISSIONS:
        profile = StudentProfile.objects.select_for_update().filter(user=user).first()
        if not profile or profile.cv.name != action.params.get("cv_name"):
            raise ValidationError("Your profile CV changed. Ask again to preview the applications.")
    action.result, action.undo_changes = undo_actions.execute(action, spec.execute)
    action.status = AIAction.Status.EXECUTED
    action.decided_at = timezone.now()
    action.save(update_fields=["result", "status", "decided_at", "undo_changes"])
    return action


@transaction.atomic
def cancel(user, action_id):
    action = AIAction.objects.select_for_update().filter(pk=action_id, user=user).first()
    if action is None:
        raise PermissionDenied("This action isn't yours.")
    if action.status == AIAction.Status.PROPOSED:
        action.status = AIAction.Status.CANCELLED
        action.decided_at = timezone.now()
        action.save(update_fields=["status", "decided_at"])
    return action
