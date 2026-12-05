# SolarSmart Lebanon

A Flask web app that helps people in Lebanon plan, use and check a home solar system.
It turns live weather data from [Open-Meteo](https://open-meteo.com/) into practical answers:
how much sun a town will get, how much a system will produce, when to run heavy appliances,
and what system a house needs.

**Live site:** https://team-charbel-elia-christ-project.onrender.com
(free Render plan: the first visit after a quiet period can take about 50 seconds).

GIN446 Web Programming, USEK. Group 2.

## What a user can do
- **Search any town in Lebanon** and see its 3-day sunshine forecast, a drawn banner for its region,
  and what an example 3 kW system would produce there.
- **Sign up / log in**, then answer one question: *"Do you already have a solar system?"*
- **Already have one:** save it (panel power, tilt, direction, battery) and get its
  3-day production forecast, the best day, the next best 4-hour window for heavy appliances,
  and a sunny / normal / cloudy label for each day.
- **Don't have one yet:** list the house's appliances, then the **planner** suggests a system
  (panels, roof area, inverter, battery, hybrid or off-grid), sized for the worst winter month.
  "I installed this" saves it as the user's system.
- **Production log:** enter the real kWh from the inverter and compare it with the estimate (accuracy %).
- **Notifications:** sunny or cloudy tomorrow, the best day for heavy appliances, panels producing
  less than expected, reminders to log readings; an unread count (bell) in the navbar.
- **Profile:** switch between "I have solar" and "planning", and choose which notifications to get.

## Team and responsibilities
| Member | Main work |
|---|---|
| **Charbel Chahine** (202401056) | External database: `api_client.py` (Open-Meteo search, town, forecasts, winter sun hours, cache). Calculations: `solar.py` (production, best window, best day, sky labels) and `sizing.py` (planner sizing). Pages: home search, results, town page, system forecast. |
| **Elia Samaha** (202400505) | Local database (`models.py`, Render PostgreSQL), sign-up / log-in / log-out, onboarding, systems CRUD and ownership checks, security configuration, error pages, notification engine, deployment. |
| **Christ Merheb** (202401517) | Appliances, planner pages and drawing, production log, notifications page, profile, base design and accessibility (navbar, CSS, Lighthouse), visuals (banner, charts, accuracy ring). |

Every pull request was reviewed by another member before merging into `main`.

## How it works
- **`app.py`** — Flask routes: each route checks the user and the input, gets data, calls the
  calculation modules and renders a template.
- **`api_client.py`** — the only file that talks to Open-Meteo (geocoding, forecast, archive).
  Contract: `None` = the API failed, `[]` / `{}` = invalid input or nothing found.
  Every call has a timeout; answers are cached in memory (towns 24 h, forecasts 30 min).
- **`solar.py`, `sizing.py`** — pure calculations, testable without Flask.
  Production per hour = panel kW × irradiance ÷ 1000 × 0.8 (performance ratio).
- **`validators.py`** — server-side validation of every form and of the search box.
- **`models.py`** — our own data only: users, systems, appliances, plans, production logs,
  notifications. A town is stored only as its Open-Meteo `place_id`; its name and coordinates
  are fetched live.
- **`templates/`** — Jinja pages; `base.html` is the shared layout.

## Security (OWASP Top 10, Week 11)
- Passwords stored only as hashes; one generic log-in error; `session.clear()` before log-in.
- Every private page needs log-in; every system, appliance, log and notification is checked
  against its owner (404 if missing, 403 if not yours).
- CSRF token on every POST form (Flask-WTF); log-out is a POST.
- Rate limits: log-in 5/min, sign-up 10/hour, town search 30/min.
- Cookies: HttpOnly, SameSite=Lax, Secure on Render; sessions end after 30 minutes of inactivity.
- All output escaped by Jinja (never `| safe` on user or API text); ORM only, no raw SQL.
- Friendly 400 / 403 / 404 / 429 / 500 pages, no stack traces; security headers; debug off on Render.
- Secrets come from environment variables, never from the code.

## Accessibility (Week 12)
Semantic HTML (one `<main>`, `<header>`, `<nav>`, `<footer>`), skip link, labels on every field,
`role="alert"` / `role="status"` messages, tables with captions, charts with text alternatives,
icons always paired with words. Lighthouse Accessibility 100 on the main pages.

## Run it locally
1. Clone the repository and open the folder in VS Code.
2. Create and activate a virtual environment:
   - Windows: `python -m venv .venv` then `.venv\Scripts\activate`
   - macOS/Linux: `python3 -m venv .venv` then `source .venv/bin/activate`
3. `pip install -r requirements.txt`
4. `python reset_db.py` (creates the local SQLite tables; it deletes local data)
5. `flask run --debug` and open http://127.0.0.1:5000

Locally no environment variables are needed (SQLite and a development key are used).

## Deployment (Render)
- Web service: `gunicorn app:app` (see `Procfile`), deployed from `main`.
- Environment variables: `DATABASE_URL` (the Render PostgreSQL **internal** URL) and
  `SECRET_KEY` (a random string of 32+ characters; the app refuses to start on Render without it).
- Tables are created by `db.create_all()` at start-up. It does not add columns to existing tables:
  after a change in `models.py`, the Render tables must be recreated.

## Known limitations
- Free Render plan: the site sleeps when unused, and the free database expires after 30 days.
- The cache and the rate-limit counters live in memory (one server process; reset on restart).
- Notifications are checked during a normal page view (at most every 3 hours per user),
  because the free plan has no background jobs.
- Estimates use Open-Meteo forecasts and an 80% performance ratio; a certified installer
  should confirm any real installation.

## AI use
AI Level 2 (Assisted), as allowed by the course. Each member keeps a log of how AI was used,
what was decided and how it was tested: `AI_LOG.md` (Charbel), `AI_LOG_CHRIST.md` (Christ).

## Credits
Weather and geocoding data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0).