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

`seed_demo` creates a coordinator, two company representatives and four students, with
placements at every stage. They share the password set in `accounts/management/commands/seed_demo.py`.
Coordinators can't sign up on the site: create real ones in `/admin/` (role = coordinator).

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
| Coordinator: placement approval, completion, students, evaluations | `coordinator/` (`services.py`, `selectors.py`) |
| Company evaluation of an intern | `internships/services.py` (`submit_evaluation`), `internships.models.Evaluation` |
| STH-57 Commute distance & travel time | `internships/commute.py` |
| AI features | `assistant/company_ai.py`, `assistant/student_ai.py`, `assistant/actions.py` |

Placements: an application the company marks "Accepted" is a placement. It becomes official
only when the coordinator approves it (`InternshipApplication.placement_status`: Pending,
Approved, Rejected, Completed). After the coordinator decides, the company can't change that
application. The company evaluates an approved placement once; the coordinator then completes it
with Pass or Fail. The faculty supervisor role is no longer used: the old `placements` app and
`documents.Placement` records stay readable in admin, but the site doesn't use them.

Layers: templates and views (presentation) call `services.py` (business logic), which read data
through scoped querysets in `selectors.py` / `applications_for_*()` (data access) over the
Django models (database). Every service re-checks the user's role and record ownership.

AI rule: searching, filtering and "does X exist" checks are plain ORM queries. The AI is only
called for judgement (ranking applicants, fit, comparisons, drafts, reading a request). Any
change the AI proposes is shown as a preview and only happens after the user confirms it.
