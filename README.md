# HU_Internship_Platform

HUIntern: Haigazian University's internship platform (Django).

## Run it locally

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo      # demo users for every role + sample data (local only)
python manage.py runserver
```

`seed_demo` creates a coordinator, two faculty supervisors, two company representatives and
four students. They share the password set in `accounts/management/commands/seed_demo.py`.
Coordinators and faculty supervisors can't sign up on the site; create real ones in `/admin/`.

Optional settings (in `.env`):

| Variable | Used for |
| --- | --- |
| `GROQ_API_KEY` | AI assistant and AI features. Without it, AI pages fall back to plain skill matching. |
| `AI_MODEL` | Model name (default `openai/gpt-oss-120b`). |
| `MAPS_ENABLED` | `0` turns off commute estimates (default on, using free OpenStreetMap services). |
| `MAPS_GEOCODER_URL`, `MAPS_ROUTER_URL` | Point commute estimates at another Nominatim / OSRM server. |

## Sprint 2 at a glance

| Story | Where |
| --- | --- |
| STH-53 Role dashboards & access control | `accounts/permissions.py`, `dashboards/views.py` |
| STH-45 Company applicant review & statuses | `internships/services.py`, `internships/views.py` |
| STH-46 / 47 Placement approval & supervisor assignment | `placements/services.py`, `documents/models.py` (`Placement`) |
| STH-48 / 49 / 50 Progress reports, feedback, evaluations | `placements/` |
| STH-57 Commute distance & travel time | `internships/commute.py` |
| AI features | `assistant/company_ai.py`, `assistant/student_ai.py`, `assistant/actions.py` |

Layers: templates and views (presentation) call `services.py` (business logic), which read data
through scoped querysets in `selectors.py` / `applications_for_*()` (data access) over the
Django models (database). Every service re-checks the user's role and record ownership.

AI rule: searching, filtering and "does X exist" checks are plain ORM queries. The AI is only
called for judgement (ranking applicants, fit, comparisons, drafts, reading a request). Any
change the AI proposes is shown as a preview and only happens after the user confirms it.
