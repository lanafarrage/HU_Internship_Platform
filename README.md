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
Create coordinators in `/admin/` with the Coordinator role. Students sign up with an address
ending in @students.haigazian.edu.lb. Company representatives use their work email. Both can
sign in immediately after signup. A local server without `DJANGO_SECRET_KEY` uses a temporary key for each process.

Optional settings (in `.env`):

| Variable | Used for |
| --- | --- |
| `GROQ_API_KEY` | AI assistant and AI features. Without it, AI pages fall back to plain skill matching. |
| `AI_MODEL` | Model name (default `openai/gpt-oss-120b`). |
| `MAPS_ENABLED` | `0` turns off commute estimates (default on, using free OpenStreetMap services). |
| `MAPS_GEOCODER_URL`, `MAPS_ROUTER_URL` | Point commute estimates at another Nominatim / OSRM server. |

## Deploy over HTTPS

Set `DJANGO_DEBUG=0`, a randomly generated `DJANGO_SECRET_KEY` of at least 50 characters,
`DJANGO_ALLOWED_HOSTS` to the deployment hostnames, and `DJANGO_PUBLIC_BASE_URL` to the exact
HTTPS origin. To enable optional SMTP delivery, configure `DJANGO_SMTP_HOST`, `DJANGO_FROM_EMAIL`, and the provider's SMTP
credentials in `DJANGO_SMTP_USER` and `DJANGO_SMTP_PASSWORD`. SMTP defaults to STARTTLS on
port 587. Set `DJANGO_SMTP_SSL=1` for implicit TLS, which defaults to port 465.

The WSGI and ASGI entry points default to `config.production`. Run
`python manage.py check --deploy --settings=config.production`, then migrate and collect
static files with the same settings module. Serve `STATIC_ROOT` from the web server. If the
load balancer terminates TLS, set `DJANGO_TRUST_HTTPS_PROXY=1` only when it overwrites incoming
`X-Forwarded-Proto` and the app is reachable exclusively through that proxy. HSTS is scoped
to the application host. You can override its duration with `DJANGO_HSTS_SECONDS`.
Enable `DJANGO_HSTS_INCLUDE_SUBDOMAINS=1` or `DJANGO_HSTS_PRELOAD=1` only after verifying
HTTPS on the relevant hosts and reviewing the preload requirements. Django reports
warnings for these optional policies when they are off.

Keep `media/documents`, `media/student_cvs`, and `media/application_cvs` outside the public
web server routes. Django's authenticated endpoints serve those files. Publish only the
media subdirectories explicitly needed for public images. Store database and media backups
privately and keep the environment configuration out of version control.

Start with a production database that contains no demo accounts. Production starts with mapping disabled. Enable it explicitly after reviewing the mapping
provider's handling of commute locations. Set `DJANGO_TIME_ZONE` if the deployment uses a
timezone other than Asia/Beirut.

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
