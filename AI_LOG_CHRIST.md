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

  
## 29 Nov 2026 — Sun charts and accuracy ring (`feature/sun-charts`)
- **Asked:** a way to show the 3-day numbers visually; Charbel agreed with conditions (plain SVG/CSS, keep the table, icon + text not colour only, partials, PR for his and Elia's templates).
- **Used:** `_sun_chart.html` — one bar per day, height = value ÷ best day × 100%, ☀/⛅/☁ icon (hidden from screen readers) + the word Sunny/Normal/Cloudy + `role="img"` with an `aria-label` listing every value; sky from Charbel's `sky_labels` when the data has it, otherwise from the share of the best day (≥ 80% sunny, < 50% cloudy). `_accuracy_ring.html` — SVG circle with `pathLength="100"` so `stroke-dasharray` = the percent; green ≥ 90, orange ≥ 75, red below.
- **Where:** charts above the tables on `town.html` (Charbel) and `system_detail.html` (Elia) — one include line each; ring beside the average on my production log. Tables and the written average are kept.
- **Tested:**
  - Town page: sunny / cloudy / sunny bars with words, tables still there. *(write what you saw)*
  - Production log: ring matches the written average and changes colour with low readings. *(write what you saw)*
  - Lighthouse Accessibility on /town/<id> and /systems/<id>/logs after the change: ___ *(write the scores)*

  
## 29 Nov 2026 — Region banner (`feature/visuals`)
- **Asked:** a picture for each town; we chose drawn landscapes instead of photos (every village gets one, no licences, no second API). Charbel's condition: coast vs mountains from the town's **elevation**, not only the region.
- **Used:** `api_client.py` now also returns `"elevation"` (Open-Meteo already sends it). `banner_scene(town)` in `app.py` picks one of 7 scenes: Beirut → city; Bekaa/Baalbek-Hermel → plain; South/Nabatieh → south_coast (< 200 m) or south_hills; other towns < 200 m → coast (sea + mountains); North/Akkar above → cedars; the rest → mountain. Unknown elevation → coast. `_region_banner.html` draws the scene in SVG; `aria-hidden="true"` because it is decoration.
- **Where:** top of the town page (Charbel, one include line) and of my planner result.
- **Tested:**
  - Jounieh → sea + mountains; Broummana → mountains, no sea; Bcharre → cedars; Zahle → fields; Tyre → olive hills + sea; Beirut → skyline. *(write what you saw)*

    - Lighthouse (29 Nov 2026, local, feature/visuals before merge): Accessibility **100** on /, /appliances, /planner, /planner/result, /notifications, /profile, /town/273140 (Performance 100, SEO 100, Best Practices 96 on all — favicon 404, fixed with an inline ☀ favicon).

    
## 4 Dec 2026 — Review fix: no invented sky in the charts (`feature/visuals`)
- **Review (Charbel):** when a day had no `sky`, `_sun_chart.html` computed one from "80% of the best shown day". That is the 3-day relative rule Elia flagged in #19: the best of 3 days is always "Sunny" and could contradict the table below. Also: indentation of the include lines, newline at the end of `app.py`.
- **Fix:** `{% set sky = d.sky %}` only — the icon and the word appear only when `solar.sky_labels` (with the winter floor) gave a label; otherwise the bar gets `sky-none` (one neutral colour, empty word kept so bars stay aligned). Re-indented my include lines to match the code around them; added the final newline in `app.py`.
- **Tested:** new check — on the town page and the system page, the chart's words equal the table's Sky column day by day; the sunshine chart shows no icon/word (3 × `sky-none`). *(write what you saw)*