# AI Log — Christ Merheb (202401517)

**Tool:** Claude (Anthropic) — AI Level 2 (Assisted).
**AI's role:** reviewed my appliance and planner code, found bugs, suggested fixes and new code.
**My role:** I read and understood every line before committing, ran the tests below myself, and can explain each route.

> Before each commit: replace every *(write what you saw)* with what actually happened when you tested.

---

## 26 Nov 2026 — Planner and appliance fixes (`feature/planner-fixes`)
- **Asked:** a review of my appliance CRUD and planner pages against the project plan.
- **Bugs found and fixed:**
  - Autonomy select reset to "0 days" after a form error: the template compared the text `"2"` with the number `2`. Now every value is compared as text.
  - Town box was empty when coming back to the planner (`town_name` was never sent). The route now looks the name up with `get_town`.
  - "Install" created a new system on every click and ignored `MAX_SYSTEMS`. It now checks for the same planned system and the limit, and the button disables itself.
  - Every planner submit added a new `Plan` row. The user's plan is now updated in place.
  - The town search read the HTML of `/search`. It now calls a small JSON route `/api/towns` (same `validate_search` rules).
- **Other changes:** validation moved to `validators.py` (`validate_appliance`, per-field errors, refuses `nan`/`inf`); `get_own_appliance` logs 403s (A09); `SQLAlchemyError` instead of `Exception`; 50-appliance limit (A06); "Add typical appliances" button; architecture drawing (SVG with `title`/`desc`); disclaimer "Estimate only — confirm with a certified installer"; `_csrf.html` include ready for Elia's CSRFProtect.
- **Tested:**
  - Planner with autonomy 2 and panel 50 W → error shown, autonomy still 2. *(write what you saw)*
  - Come back to /planner → town name shown. *(write what you saw)*
  - Double-click "I installed this" → only one system. *(write what you saw)*
  - Appliance with day 13 h + night 12 h → error under "night hours". *(write what you saw)*
  - Log in as user B, open /appliances/<A's id>/edit → 403, warning in the terminal. *(write what you saw)*

  
## 26 Nov 2026 — Production log and accuracy (`feature/production-log`)
- **Asked:** how to build `/systems/<id>/logs` and compare a reading with the estimate.
- **Used:** `validate_log` (date not in the future, last 365 days, 0–500 kWh, refuses `nan`); `UNIQUE(system_id, date)` → `IntegrityError` → `rollback()` → message under the date (Week 10); `get_own_log` checks the owner through `log.system.user_id`.
- **My decisions:** the estimate reuses Charbel's `get_forecast(..., past_days=7)` + `solar.hourly_kwh` + `solar.daily_kwh`, so it is the same number as the forecast page; older readings show "—". Accuracy = measured ÷ estimate × 100; under 75% is marked "low" (same threshold as the `underperform` notification). "Today" is Lebanese time.
- **Tested:**
  - Add a reading for today → shown with estimate and accuracy. *(write what you saw)*
  - Add the same day again → "You already logged this day." *(write what you saw)*
  - Tomorrow's date / 600 kWh → errors under the fields. *(write what you saw)*
  - User B tries to delete A's reading → 403. *(write what you saw)*


## 29 Nov 2026 — Notifications page + missing CSS (`feature/notifications-page`)
- **Asked:** the routes and page for listing, reading and deleting notifications.
- **Used:** `/notifications` (newest 100, only mine), POST `/notifications/<id>/read`, POST `/notifications/read-all` (one `UPDATE` filtered by `user_id`), POST `/notifications/<id>/delete`; `get_own_notification` (404 / 403 + log warning); `safe_link` only allows our own paths (`/...`, not `//...` or `https://...`), so a notification can never send users to another site.
- **`add_notification(...)` helper:** `UNIQUE(user_id, event_key)` → `IntegrityError` → `rollback()` → returns `False`, so the same event is never stored twice. The planner uses it for `plan_ready` (key `plan_ready:plan<id>`); Elia can reuse it in `check_events`.
- **Bug found:** `static/planner.css` and the `style.css` lines from my planner and production-log branches never reached `main` (my first commit had 8 files instead of 10), so the architecture drawing showed black boxes. Restored them here; delete buttons are red again (`.button.button-danger` beats `button[type=submit]`).
- **Cleanup (Charbel's review of #17):** removed the unused imports (`timedelta`, `timezone`, `ZoneInfoNotFoundError`) and moved `validate_log`'s date imports to the top of `validators.py`.
- **Lesson:** after pushing, compare GitHub's "Files changed" list with the files I meant to commit.
- **Tested:**
  - Save the planner twice → "Your suggested solar system is ready." appears once. *(write what you saw)*
  - Mark read / mark all as read / delete → the unread number changes. *(write what you saw)*
  - User B tries to delete A's notification → 403. *(write what you saw)*
  - Planner result → drawing with light boxes, not black. *(write what you saw)*

  
## 29 Nov 2026 — Profile and preferences (`feature/profile`)
- **Asked:** a profile page with a summary and the notification preferences.
- **Used:** GET `/profile` (counts filtered by `user_id`: systems, appliances, unread notifications, plan yes/no); POST saves `has_solar` (allow-list yes/no, same meaning as the welcome question), `notify_weather`, `notify_performance` (an unticked checkbox sends nothing → `False`); Post/Redirect/Get. The email in the navbar now links to the profile.
- **For Elia:** `notify_weather` / `notify_performance` are the switches his `check_events` should read before creating weather or performance notifications.
- **Tested:**
  - Untick both boxes, save, reload → still unticked. *(write what you saw)*
  - Switch to "No, I am planning one" → saved; the welcome question is not asked again. *(write what you saw)*
  - Send `has_solar=maybe` (DevTools: change a radio's value) → error message, nothing saved. *(write what you saw)*

  
## 29 Nov 2026 — Base design and accessibility (`feature/base-design`)
- **Asked:** a review of `base.html` and `style.css` against the Week 12 accessibility checklist.
- **Changed in `base.html`:** skip link ("Skip to main content") + `<main id="main">`; `aria-label="Main"` on the menu; `aria-current="page"` on the open page (a small `nav_link` macro); flash messages use their category (`error` → red + `role="alert"`, `success` → green + `role="status"`); logout form gets the `_csrf.html` include. Kept Charbel's brand, description and footer.
- **Changed in `style.css`** (one block at the end, teammates' rules untouched): skip-link style, wrapping navbar on phones, coloured flash messages, one blue button colour everywhere (some pages were green), 44 px inputs with a visible border, darker hint text.
- **Checked:** contrast of every colour pair with the WCAG formula (lowest 4.9:1, white on the blue buttons); an automatic check of all 18 pages (lang, title, one h1, heading order, labels, alt text, button/link text, unique ids, skip link, aria-current) — all pass; the same check fails on the old main (no skip link), so it really detects problems.
- **Tested:**
  - Tab from the top of any page → "Skip to main content" appears first; Enter jumps to the content. *(write what you saw)*
  - Chrome DevTools phone view (iPhone 12) → menu wraps, no sideways scrolling. *(write what you saw)*
  - Lighthouse (Accessibility) before: ___ after: ___ on /, /appliances, /planner, /planner/result, /notifications, /profile. *(write the scores)*