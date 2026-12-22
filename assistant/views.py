import json
import re

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import Roles

from . import actions, company_ai, student_ai
from .models import AIAction
from .services import AssistantError, ask_assistant

HISTORY_KEY = "assistant_history"


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _is_rate_limited(user_id):
    """Allow at most AI_RATE_LIMIT_PER_MINUTE questions per user per minute."""
    key = f"assistant:rate:{user_id}"
    if cache.add(key, 1, timeout=60):
        return False
    try:
        count = cache.incr(key)
    except ValueError:            # key expired between add() and incr()
        cache.set(key, 1, timeout=60)
        return False
    return count > settings.AI_RATE_LIMIT_PER_MINUTE


@login_required
def assistant_home(request):
    if request.user.role in (Roles.STUDENT, Roles.COMPANY_REP):
        return redirect("assistant:action_new")
    return chat_view(request)


@login_required
def chat_view(request):
    history = request.session.get(HISTORY_KEY, [])
    return render(request, "assistant/chat.html", {
        "history": history,
        "max_length": settings.AI_MAX_QUESTION_LENGTH,
    })


@login_required
@require_POST
def ask_view(request):
    try:
        payload = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return _error("Invalid request.", 400)
    if not isinstance(payload, dict) or not isinstance(payload.get("message"), str):
        return _error("Invalid request.", 400)

    message = payload["message"].strip()
    if not message:
        return _error("Please type a question.", 400)
    if len(message) > settings.AI_MAX_QUESTION_LENGTH:
        return _error(
            f"Your question is too long (max {settings.AI_MAX_QUESTION_LENGTH} characters).", 400)

    if _is_rate_limited(request.user.id):
        return _error("You're asking too fast. Please wait a moment and try again.", 429)

    history = request.session.get(HISTORY_KEY, [])
    action_url = ""
    try:
        if request.user.role == Roles.COORDINATOR and _starts_with_action(message, "approve|accept"):
            action = _propose_coordinator_approval(request.user, message)
            action_url = reverse("assistant:action_detail", args=[action.pk])
            reply = "Your placement approval is ready to review."
        elif request.user.role == Roles.STUDENT and _starts_with_action(message, "apply|withdraw|archive"):
            action = student_ai.propose_application_action(request.user, message)
            action_url = reverse("assistant:action_detail", args=[action.pk])
            reply = "Your action is ready to review."
        elif request.user.role == Roles.COMPANY_REP and _starts_with_action(
                message, "delete|remove|reject|accept|rank|archive|close|lock|unpublish|reopen|unlock|republish|reset"):
            action = company_ai.propose_recruitment_action(request.user, message)
            if isinstance(action, dict):
                action_url = reverse("assistant:rank_applicants", args=[action["rank_listing_id"]])
                reply = "Your applicant ranking is ready."
            else:
                action_url = reverse("assistant:action_detail", args=[action.pk])
                reply = "Your action is ready to review."
        else:
            reply = ask_assistant(request.user, message, history)
    except ValidationError as error:
        return _error(" ".join(error.messages), 400)
    except AssistantError as error:
        return _error(error.message, error.status)

    history = history + [
        {"role": "user", "content": message},
        {"role": "assistant", "content": reply, **({"action_url": action_url} if action_url else {})},
    ]
    request.session[HISTORY_KEY] = history[-settings.AI_HISTORY_LIMIT:]
    return JsonResponse({"reply": reply, **({"action_url": action_url} if action_url else {})})


def _propose_coordinator_approval(user, message):
    match = re.fullmatch(
        r"(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:approve|accept)\s+(?:the\s+)?"
        r"(?P<selection>all|top\s+(?P<count>\d+))\s+(?:applicants?|placements?|applications?)\s+"
        r"(?:for|in)\s+(?:the\s+)?(?P<keyword>[\w &+-]+)",
        message.rstrip(" .!?"), re.IGNORECASE,
    )
    if not match:
        raise ValidationError("Try 'approve the top 3 applicants for Cybersecurity Internship' or 'approve all placements for Software Engineering'.")
    keyword = match["keyword"].strip()
    count = actions.validate_count(match["count"]) if match["count"] else None
    explanation = "Only applications accepted by the company and awaiting coordinator approval are included."
    if count is not None:
        explanation += " Ranked by required-skill match, with newer applications first when scores tie."
    return actions.propose(user, AIAction.Kind.APPROVE_PLACEMENTS, message,
                           {"listing_keyword": keyword, "count": count}, explanation)


def _starts_with_action(message, verbs):
    return re.match(rf"^(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:{verbs})\b", message, re.IGNORECASE)


@login_required
@require_POST
def clear_view(request):
    request.session.pop(HISTORY_KEY, None)
    return JsonResponse({"ok": True})