"""
SolarSmart Lebanon -- a Flask web app: solar forecasts, sizing and tracking for homes in Lebanon.

Content comes from an external API (see api_client.py). The only data stored
is user accounts and their own data: systems, appliances... (see models.py). Authentication is
email + password with Flask sessions.

Run locally:   flask run --debug    ->   http://127.0.0.1:5000
"""
import os
from datetime import datetime, timedelta  # current date and time; timedelta = a duration (session lifetime)
from functools import wraps
from zoneinfo import ZoneInfo  # Lebanese time (Asia/Beirut); tzdata provides the data on Windows

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, g)  # g = per-request storage (Week 9: g.user)
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy.exc import IntegrityError, SQLAlchemyError  # IntegrityError = a broken unique rule; SQLAlchemyError = any database error
from werkzeug.middleware.proxy_fix import ProxyFix  # trust Render's proxy for the visitor's real IP and https
from flask_wtf.csrf import CSRFProtect, CSRFError  # CSRF tokens on every POST form (Week 11, A01)
from flask_limiter import Limiter  # rate limiting: stop brute force (Week 11)
from flask_limiter.util import get_remote_address  # limits are counted per visitor IP address

from models import db, User, Appliance, Plan, SolarSystem, ProductionLog, Notification, utc_now
import api_client
import solar  # our calculations (daily sunshine summary)
import sizing
from validators import (validate_signup, validate_login, validate_search, validate_system, 
                        validate_plan, validate_appliance, validate_log, SYSTEM_RANGES)

app = Flask(__name__)

# ---------- security configuration (Week 11, A02 misconfiguration) ----------
ON_RENDER = os.environ.get("RENDER") == "true"  # Render always sets RENDER=true; on our laptops it's missing

SECRET_KEY = os.environ.get("SECRET_KEY", "")  # signs the session cookie; never written in the code
if ON_RENDER and len(SECRET_KEY) < 32:  # missing or too short on the live site
    raise RuntimeError("Set a long random SECRET_KEY in Render's environment "  # refuse to start: a weak key
                       "(python -c \"import secrets; print(secrets.token_hex(32))\")")  # lets anyone forge a session
app.secret_key = SECRET_KEY or "dev-only-local-key"  # the fallback is only reachable on a laptop (never on Render)

app.config.update(  # cookie and request settings (Week 9 + Week 11 slides)
    SESSION_COOKIE_HTTPONLY=True,  # JavaScript can't read the session cookie (blocks theft through XSS)
    SESSION_COOKIE_SAMESITE="Lax",  # the cookie isn't sent with cross-site POSTs (CSRF help)
    SESSION_COOKIE_SECURE=ON_RENDER,  # HTTPS-only on Render; off locally, where http://127.0.0.1 would drop it
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),  # log out after 30 minutes without any request
    MAX_CONTENT_LENGTH=1024 * 1024,  # refuse request bodies over 1 MB: our forms are tiny (denial-of-service help)
)

if ON_RENDER:  # Render puts a proxy in front of the app
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)  # use the visitor's IP and https from that ONE proxy

csrf = CSRFProtect(app)  # every POST now needs a valid csrf_token, or Flask answers 400 (see handle_csrf_error)
limiter = Limiter(get_remote_address, app=app,  # count requests per visitor IP address
                  storage_uri="memory://")  # counters kept in memory (one Render instance; reset on restart)


EXAMPLE_KW = 3          # example system size: 3 kW, a typical Lebanese home system
EXAMPLE_TILT = 30       # panels tilted 30°, close to the best angle for Lebanon's latitude
EXAMPLE_AZIMUTH = 0     # 0 = facing south in Open-Meteo (-90 east, 90 west)
LEBANON = ZoneInfo("Asia/Beirut")  # Open-Meteo times are in Lebanese time, so "now" must be too

def system_production(lat, lon, panel_kw, tilt, azimuth):
    """Run one solar system through the solar functions: daily kWh with sky labels, best day, best window."""
    forecast = api_client.get_forecast(lat, lon, tilt, azimuth, past_days=7)  # last 7 days + today + next 2 days
    if forecast is None:  # None = the API failed (our api_client contract)
        return None  # the page shows an error message
    hourly = solar.hourly_kwh(forecast, panel_kw)  # kWh produced each hour by this system
    all_days = solar.daily_kwh(hourly)  # total kWh per day, past and future
    winter_sun = api_client.get_winter_sun_hours(lat, lon)  # worst month's sun hours (always a number: 2.5 fallback, cached 24 h)
    floor = solar.winter_day_kwh(panel_kw, winter_sun)  # what this system makes on an ordinary winter day
    labels = solar.sky_labels(all_days, floor)  # sunny / cloudy / normal, never "sunny" below the floor
    now = datetime.now(LEBANON).strftime("%Y-%m-%dT%H:%M")  # current Lebanese time, same format as the API's times
    today = now[:10]  # e.g. "2026-11-28"
    daily = [dict(day, sky=labels.get(day["date"]))  # copy each day and add its label
             for day in all_days if day["date"] >= today]  # only today and later go in the table
    best = solar.best_day(daily)  # the best day among today and later (or None)
    window = solar.next_best_window(hourly, now)  # best 4 hours that haven't finished yet
    return {"kw": panel_kw, "daily": daily, "best_day": best, "best_window": window}  # one dict for the template


def example_system(lat, lon):
    """The town page's fixed example: 3 kW, tilt 30°, facing south."""
    return system_production(lat, lon, EXAMPLE_KW, EXAMPLE_TILT, EXAMPLE_AZIMUTH)  # same code as a real system


def database_uri():
    """PostgreSQL on Render (DATABASE_URL), else a local SQLite file."""
    url = os.environ.get("DATABASE_URL")
    if url:
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
        return url
    return "sqlite:///" + os.path.abspath("app.db")


app.config["SQLALCHEMY_DATABASE_URI"] = database_uri()
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
# Database connection health (fixes the intermittent "SSL connection has been closed unexpectedly" on Render)
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {   # options passed to SQLAlchemy's create_engine()
    "pool_pre_ping": True,                    # test each pooled connection with a tiny "SELECT 1" before using it;
                                              # if Render closed it, SQLAlchemy opens a fresh one instead of crashing
    "pool_recycle": 280,                      # throw away connections older than 280 s before the server drops them
}
db.init_app(app)                              # must stay AFTER the options, because the engine is built from them
with app.app_context():
    db.create_all()


@app.context_processor
def inject_globals():
    """Make the logged-in user and their unread count (the bell) available in every template."""
    user = g.get("user")  # set by load_current_user (None if logged out); no second user query
    unread = (Notification.query.filter_by(user_id=user.id, is_read=False).count()  # one COUNT query, only MY rows
              if user else 0)  # logged out -> no bell
    return {"current_user": user, "unread_count": unread}  # used by base.html


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first.")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


@app.before_request  # runs before EVERY request (Week 9: "Current user on each request")
def load_current_user():  # find who is logged in, once per request
    g.user = None  # default: nobody is logged in
    user_id = session.get("user_id")  # the id saved at log-in (None if not logged in)
    if user_id is not None:  # someone claims to be logged in
        user = db.session.get(User, user_id)  # load that user from the database
        if user is None:  # the account no longer exists (deleted)
            session.clear()  # end the session, so login_required sends them to /login
        else:  # the account exists
            g.user = user  # routes can use g.user instead of querying again


# ---------- content (from your API) --------------------------------
@app.route("/")
def home():
    return render_template("home.html")


@app.route("/search")  # GET /search?q=jounieh -> results page
@limiter.limit("30 per minute")  # each search calls Open-Meteo: stop one visitor from flooding it (Week 11)
def search():  # show the towns that match the search box
    errors, query = validate_search(request.args)  # check ?q=...; query = cleaned text, errors = {} if valid
    towns = []  # default: no towns to show
    api_failed = False  # becomes True if Open-Meteo is down or slow
    if not errors:  # only call the API when the input is valid
        result = api_client.search_towns(query)  # a list of towns, [] (no match) or None (API failed)
        if result is None:  # the API failed -> show "service unavailable"
            api_failed = True  # the template uses this to show the error message
        else:  # the API answered
            towns = result  # list of towns (may be empty)
    return render_template("results.html", query=query, towns=towns, errors=errors, api_failed=api_failed)  # send everything to the page


def nice_date(value):  # "2026-11-24" -> "Tue 24 Nov" for the dashboard
    """Turn an API date into a short, friendly label; leave anything else as it is."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%a %d %b")  # parse the text date, then format it
    except (TypeError, ValueError):  # None or not a date -> no crash
        return value  # show it unchanged


app.jinja_env.filters["nice_date"] = nice_date  # templates can write {{ day.date | nice_date }}


@app.route("/town/<int:place_id>")  # GET /town/273140; <int:...> makes Flask return 404 for /town/abc
def town(place_id):  # show one town and its 3-day sunshine forecast
    data = api_client.get_town(place_id)  # town dict, {} (no such town) or None (API failed)
    if data is None:  # Open-Meteo down or slow
        return render_template("town.html", town=None, api_failed=True), 503  # 503 = "service unavailable"
    if not data:  # {} -> bad id, unknown id, or a town outside Lebanon
        abort(404)  # standard "page not found"
    hours = api_client.get_town_forecast(data["lat"], data["lon"])  # hourly sunshine, [] (invalid) or None (API failed)
    forecast = solar.daily_sunshine(hours) if hours else []  # one summary per day; [] if no hours
    example = example_system(data["lat"], data["lon"])  # 3 kW example: daily kWh, best day, best window (None if API failed)
    winter_sun = api_client.get_winter_sun_hours(data["lat"], data["lon"])  # worst month's sun hours (cached 24 h; 2.5 fallback)
    return render_template("town.html", town=data, api_failed=False,  # show the town
        forecast=forecast, forecast_failed=hours is None,  # + forecast, or a "forecast unavailable" flag
        example=example, winter_sun=winter_sun)  # + the 3 kW example system and the winter sun hours (a tile)

# ===================================================================
# AUTHENTICATION  --  YOU BUILD THIS (sign-up, log-in, log-out, sessions)
# ===================================================================
# This is YOUR work. The routes below are stubs. Implement them using what
# you learned in the "Sessions & Login" slides. Tools already imported for
# you at the top: generate_password_hash, check_password_hash, session,
# and the validators validate_signup / validate_login.
#
# What each route should do:
#   signup (POST): validate the form; reject an email that already exists;
#                  hash the password; create the User; store session["user_id"];
#                  redirect home.
#   login  (POST): validate; find the user by email; check_password_hash;
#                  on success store session["user_id"]; else show an error.
#   logout        : session.clear(); redirect home.
# The appliances and systems sections below show how the logged-in user is used.

# A real hash of a random password, made once at start-up. When an email does not exist,
# log-in still runs check_password_hash against this, so a missing account takes the same
# time as a wrong password (an attacker can't use the response time to find valid emails).
DUMMY_HASH = generate_password_hash(os.urandom(16).hex())  # nobody knows this password


@app.route("/signup", methods=["GET", "POST"])  # GET shows the form, POST creates the account
@limiter.limit("10 per hour", methods=["POST"])  # at most 10 sign-up attempts per hour per IP (mass fake accounts)
def signup():  # create a new account
    if request.method == "POST":  # the form was submitted
        errors, email = validate_signup(request.form)  # check every field on the server (never trust the browser)
        if not errors and User.query.filter_by(email=email).first():  # input is fine, but the email is taken
            errors["email"] = "This email can't be used. If it's yours, log in instead."  # no "already registered" detail
        if errors:  # something is wrong -> show the form again
            return render_template("signup.html", errors=errors,  # the messages under each field
                                   data={"email": email}), 400  # keep the email typed (never the password); 400 = bad input
        user = User(email=email,  # the new row, email already lower-case and trimmed
                    password_hash=generate_password_hash(request.form["password"]))  # store ONLY the hash
        db.session.add(user)  # stage the new user
        try:  # the commit can still fail if two sign-ups use the same email at the same moment
            db.session.commit()  # save -> user.id is created
        except IntegrityError:  # the unique rule on email blocked it
            db.session.rollback()  # undo the failed write (Week 10)
            errors["email"] = "This email can't be used. If it's yours, log in instead."  # same message as above
            return render_template("signup.html", errors=errors, data={"email": email}), 400  # show the form again
        session.clear()  # drop anything already in the session (against session fixation)
        session["user_id"] = user.id  # log the new user in: store only the small id
        session.permanent = True  # use PERMANENT_SESSION_LIFETIME (30 minutes of inactivity)
        flash("Welcome! Your account was created.")  # one-time message on the next page
        return redirect(url_for("welcome"))  # next step: the onboarding question
    return render_template("signup.html", errors={}, data={})  # GET: empty form


@app.route("/login", methods=["GET", "POST"])  # GET shows the form, POST checks the credentials
@limiter.limit("5 per minute", methods=["POST"])  # 6th attempt in a minute -> 429 (password guessing, Week 11)
def login():  # start a session for an existing user
    if request.method == "POST":  # the form was submitted
        errors, email = validate_login(request.form)  # both fields filled in?
        if errors:  # an empty field -> show the form again
            return render_template("login.html", errors=errors, data={"email": email}), 400  # 400 = bad input
        password = request.form["password"]  # the typed password (only used for checking, never stored)
        user = User.query.filter_by(email=email).first()  # the account with this email, or None
        stored_hash = user.password_hash if user else DUMMY_HASH  # no account -> check against the dummy hash
        password_ok = check_password_hash(stored_hash, password)  # always runs, so both cases take the same time
        if user is None or not password_ok:  # wrong email OR wrong password
            app.logger.warning("Failed log-in for %r", email)  # %r escapes newlines (no fake log lines); never the password
            errors["form"] = "Email or password is incorrect."  # ONE message for both cases (Week 9)
            return render_template("login.html", errors=errors, data={"email": email}), 401  # 401 = not authenticated
        session.clear()  # new login -> brand-new session (against session fixation)
        session["user_id"] = user.id  # remember who is logged in
        session.permanent = True  # use PERMANENT_SESSION_LIFETIME (30 minutes of inactivity)
        flash("You are logged in.")  # one-time message
        if user.has_solar is None:  # never answered the onboarding question
            return redirect(url_for("welcome"))  # ask it now
        return redirect(url_for("home"))  # fixed destination (no ?next= -> no open redirect)
    return render_template("login.html", errors={}, data={})  # GET: empty form


@app.route("/logout", methods=["POST"])  # POST only: a link or <img> on another site can't log users out
def logout():  # end the session
    session.clear()  # remove everything, including user_id
    flash("You have been logged out.")  # one-time message
    return redirect(url_for("home"))  # back to the home page


@app.route("/welcome", methods=["GET", "POST"])  # onboarding: "Do you already have a solar system?"
@login_required  # only for logged-in users
def welcome():  # ask once, remember the answer in user.has_solar
    if request.method == "POST":  # one of the two buttons was clicked
        answer = request.form.get("has_solar", "")  # "yes", "no", or anything a tampered form sends
        if answer not in ("yes", "no"):  # only these two values are accepted
            flash("Please choose one of the two options.")  # explain the problem
            return render_template("welcome.html"), 400  # ask again; 400 = bad input
        g.user.has_solar = (answer == "yes")  # True = owner, False = future owner
        db.session.commit()  # save the answer
        if g.user.has_solar:  # already owns a system
            flash("Great! Search for your town, then add your system from the town page.")  # how to start
            return redirect(url_for("system_new"))  # the add-system page explains the steps
        flash("Let's plan your system: start by adding your appliances.")  # first step of the planner
        return redirect(url_for("appliances"))  # Christ's appliance pages (the planner's input)
    return render_template("welcome.html")  # GET: show the question


# ---------- solar systems (login required) ------------------------
MAX_SYSTEMS = 10  # limit per user, so one account can't fill the database with rows


def get_own_system(system_id):  # load a system and make sure it belongs to the logged-in user
    system = db.session.get(SolarSystem, system_id)  # the row with this id, or None
    if system is None:  # no system with this id
        abort(404)  # "page not found"
    if system.user_id != g.user.id:  # it exists, but belongs to someone else
        app.logger.warning("User %s was refused system %s", g.user.id, system_id)  # log it (Week 11)
        abort(403)  # "forbidden"
    return system  # safe to show or change


def check_town(place_id):  # validate a town id with Open-Meteo before saving it
    if place_id is None:  # missing or not a whole number
        return None, "Choose a town first: search for it, then use \"Add a system in this town\"."
    town = api_client.get_town(place_id)  # town dict, {} (unknown / outside Lebanon) or None (API failed)
    if town is None:  # Open-Meteo is down or slow
        return None, "We can't check the town right now. Please try again in a minute."
    if not town:  # {} -> not a valid Lebanese town
        return None, "This town is not valid. Please search for it again."
    return town, None  # the town's details, no error


@app.route("/systems")  # GET /systems -> my solar systems
@login_required  # only for logged-in users
def systems():  # list the logged-in user's systems
    my_systems = (SolarSystem.query  # only this user's rows (never all systems)
                  .filter_by(user_id=g.user.id)  # the ownership filter
                  .order_by(SolarSystem.name)  # alphabetical
                  .all())  # run the query -> list of SolarSystem objects
    towns = {}  # place_id -> town name, to show where each system is
    for place_id in {s.place_id for s in my_systems}:  # each different town once (the API answer is cached)
        town = api_client.get_town(place_id)  # town dict, {} or None
        towns[place_id] = town["name"] if town else None  # None -> the page shows "Town unavailable"
    return render_template("systems.html", systems=my_systems, towns=towns)  # show the list


@app.route("/systems/new", methods=["GET", "POST"])  # GET = form, POST = save
@login_required  # only for logged-in users
def system_new():  # add a solar system
    if request.method == "POST":  # the form was submitted
        place_id = request.form.get("place_id", type=int)  # hidden field; None if missing or not a number
    else:  # GET: the town comes from the link on the town page
        place_id = request.args.get("place_id", type=int)  # /systems/new?place_id=273140
    if place_id is None:  # no town chosen yet
        return render_template("system_form.html", system=None, town=None,  # explain how to choose a town
                               errors={}, form_data={})
    town, town_error = check_town(place_id)  # never trust the id: hidden fields and URLs can be edited
    if town_error:  # missing, unknown, or the API failed
        flash(town_error)  # explain the problem
        return render_template("system_form.html", system=None, town=None,  # back to the "choose a town" step
                               errors={}, form_data={}), 400  # 400 = bad request
    if request.method == "POST":  # town is valid -> check the other fields
        errors, values = validate_system(request.form)  # name + 4 numbers
        if not errors and len(g.user.systems) >= MAX_SYSTEMS:  # the user already has the maximum
            errors["form"] = f"You can have at most {MAX_SYSTEMS} systems."
        if errors:  # something is wrong -> show the form again with the messages
            return render_template("system_form.html", system=None, town=town,
                                   errors=errors, form_data=request.form), 400
        system = SolarSystem(user_id=g.user.id, place_id=place_id, **values)  # owner from the SESSION, never from the form
        g.user.has_solar = True  # whoever adds a system is now an owner
        db.session.add(system)  # stage the new row
        try:  # the database can still fail
            db.session.commit()  # save it
        except SQLAlchemyError:  # any database error
            db.session.rollback()  # undo, so the session is clean (Week 10)
            app.logger.exception("Could not save system")  # full error in the server log only
            flash("Could not save the system. Please try again.")  # simple message for the user
            return render_template("system_form.html", system=None, town=town,
                                   errors={}, form_data=request.form), 500
        flash("System added.")  # success message
        return redirect(url_for("system_detail", system_id=system.id))  # show the new system
    return render_template("system_form.html", system=None, town=town,  # GET with a valid town: empty form
                           errors={}, form_data={})


@app.route("/systems/<int:system_id>")  # GET /systems/5
@login_required  # only for logged-in users
def system_detail(system_id):  # one system's page (Chahine adds its forecast here)
    system = get_own_system(system_id)  # 404 if missing, 403 if not yours
    town = api_client.get_town(system.place_id)  # town dict, {} or None
    production = (system_production(town["lat"], town["lon"], system.panel_kw, system.tilt, system.azimuth)
                  if town else None)  # this system's 3-day forecast; None if the town or the API failed
    return render_template("system_detail.html", system=system, town=town or None,  # {} and None both -> "Town unavailable"
                           production=production)  # + the forecast for this system
@app.route("/systems/<int:system_id>/edit", methods=["GET", "POST"])  # GET = form, POST = save
@login_required  # only for logged-in users
def system_edit(system_id):  # change a system (its town stays the same)
    system = get_own_system(system_id)  # 404 if missing, 403 if not yours
    town = api_client.get_town(system.place_id) or None  # only to show the town name
    if request.method == "POST":  # the form was submitted
        errors, values = validate_system(request.form)  # name + 4 numbers (any place_id in the form is ignored)
        if errors:  # show the form again with the messages
            return render_template("system_form.html", system=system, town=town,
                                   errors=errors, form_data=request.form), 400
        for field, value in values.items():  # copy each cleaned value onto the row
            setattr(system, field, value)  # e.g. system.panel_kw = 3.5
        try:  # the database can still fail
            db.session.commit()  # save the changes
        except SQLAlchemyError:  # any database error
            db.session.rollback()  # undo
            app.logger.exception("Could not update system")  # details in the server log only
            flash("Could not update the system. Please try again.")
            return render_template("system_form.html", system=system, town=town,
                                   errors={}, form_data=request.form), 500
        flash("System updated.")  # success message
        return redirect(url_for("system_detail", system_id=system.id))  # back to the system page
    return render_template("system_form.html", system=system, town=town,  # GET: form filled with current values
                           errors={}, form_data={})


@app.route("/systems/<int:system_id>/delete", methods=["POST"])  # POST only: a link can't delete
@login_required  # only for logged-in users
def system_delete(system_id):  # delete a system and its production logs
    system = get_own_system(system_id)  # 404 if missing, 403 if not yours
    try:  # the database can fail
        db.session.delete(system)  # its ProductionLog rows go too (cascade in models.py)
        db.session.commit()  # save the deletion
    except SQLAlchemyError:  # any database error
        db.session.rollback()  # undo
        app.logger.exception("Could not delete system")  # details in the server log only
        flash("Could not delete the system. Please try again.")
    else:  # no error
        flash("System deleted.")
    return redirect(url_for("systems"))  # back to the list


# ===================================================================
#  SECTION -- appliances, planner (login required)
# ===================================================================
MAX_APPLIANCES = 50  # limit per user, so one account can't fill the database (A06: limits on counts)

# Typical Lebanese house loads, offered once so the user only has to edit them (proposal: "pre-filled").
TYPICAL_APPLIANCES = (  # (name, watts of one unit, quantity, hours by day, hours by night)
    ("Fridge", 150, 1, 12, 12),  # runs all the time (the compressor cycles on and off)
    ("LED lights", 10, 8, 2, 5),  # mostly in the evening
    ("TV", 100, 1, 3, 3),
    ("Internet router", 10, 1, 12, 12),  # on 24 hours
    ("Washing machine", 500, 1, 1, 0),  # best run in the sunny window
    ("Water pump", 750, 1, 0.5, 0),  # short daytime use
    ("Ceiling fan", 60, 2, 4, 4),
    ("Phone and laptop chargers", 65, 2, 2, 2),
)


def get_own_appliance(appliance_id):  # load an appliance and make sure it belongs to the logged-in user
    appliance = db.session.get(Appliance, appliance_id)  # the row with this id, or None
    if appliance is None:  # no appliance with this id
        abort(404)  # "page not found"
    if appliance.user_id != g.user.id:  # it exists, but belongs to someone else
        app.logger.warning("User %s was refused appliance %s", g.user.id, appliance_id)  # log it (A09)
        abort(403)  # "forbidden"
    return appliance  # safe to show or change


def my_appliances():  # the logged-in user's appliances, alphabetical
    return Appliance.query.filter_by(user_id=g.user.id).order_by(Appliance.name).all()  # ownership filter


@app.route("/appliances")  # GET /appliances -> my appliances
@login_required  # only for logged-in users
def appliances():  # list the user's appliances
    items = my_appliances()  # only this user's rows
    summary = sizing.load_summary(appliance_dicts(items)) if items else None  # live totals under the list
    return render_template("appliances.html", appliances=items, summary=summary)


@app.route("/appliances/new", methods=["GET", "POST"])  # GET = form, POST = save
@login_required
def appliance_new():  # add one appliance
    if request.method == "POST":  # the form was submitted
        errors, values = validate_appliance(request.form)  # check every field on the server
        if not errors and len(g.user.appliances) >= MAX_APPLIANCES:  # already at the limit
            errors["form"] = f"You can have at most {MAX_APPLIANCES} appliances."
        if errors:  # show the form again with a message under each wrong field
            return render_template("appliance_form.html", appliance=None,
                                   errors=errors, form_data=request.form), 400  # 400 = bad input
        db.session.add(Appliance(user_id=g.user.id, **values))  # owner from the SESSION, never from the form
        try:  # the database can still fail
            db.session.commit()  # save it
        except SQLAlchemyError:  # any database error
            db.session.rollback()  # undo, so the session stays usable (Week 10)
            app.logger.exception("Could not save appliance")  # details in the server log only
            flash("Could not save the appliance. Please try again.", "error")
            return render_template("appliance_form.html", appliance=None,
                                   errors={}, form_data=request.form), 500
        flash("Appliance added.", "success")
        return redirect(url_for("appliances"))  # Post/Redirect/Get: refresh won't add it twice
    return render_template("appliance_form.html", appliance=None, errors={}, form_data={})  # GET: empty form


@app.route("/appliances/typical", methods=["POST"])  # POST only: it writes to the database
@login_required
def appliance_typical():  # add the typical Lebanese appliances in one click (only when the list is empty)
    if g.user.appliances:  # already has appliances -> don't add duplicates
        flash("You already have appliances. Edit them or add new ones one by one.", "error")
        return redirect(url_for("appliances"))
    for name, power_w, quantity, hours_day, hours_night in TYPICAL_APPLIANCES:  # one row per typical load
        db.session.add(Appliance(user_id=g.user.id, name=name, power_w=power_w, quantity=quantity,
                                 hours_day=hours_day, hours_night=hours_night))
    try:
        db.session.commit()  # all rows saved together (one transaction)
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not add typical appliances")
        flash("Could not add the appliances. Please try again.", "error")
    else:
        flash("Typical appliances added. Edit them so they match your house.", "success")
    return redirect(url_for("appliances"))


@app.route("/appliances/<int:appliance_id>/edit", methods=["GET", "POST"])
@login_required
def appliance_edit(appliance_id):  # change one appliance
    appliance = get_own_appliance(appliance_id)  # 404 if missing, 403 if not yours
    if request.method == "POST":
        errors, values = validate_appliance(request.form)
        if errors:
            return render_template("appliance_form.html", appliance=appliance,
                                   errors=errors, form_data=request.form), 400
        for field, value in values.items():  # copy each cleaned value onto the row
            setattr(appliance, field, value)  # e.g. appliance.power_w = 150
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not update appliance")
            flash("Could not update the appliance. Please try again.", "error")
            return render_template("appliance_form.html", appliance=appliance,
                                   errors={}, form_data=request.form), 500
        flash("Appliance updated.", "success")
        return redirect(url_for("appliances"))
    return render_template("appliance_form.html", appliance=appliance, errors={}, form_data={})  # GET: filled form


@app.route("/appliances/<int:appliance_id>/delete", methods=["POST"])  # POST only: a link can't delete
@login_required
def appliance_delete(appliance_id):
    appliance = get_own_appliance(appliance_id)  # 404 / 403 checks
    try:
        db.session.delete(appliance)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not delete appliance")
        flash("Could not delete the appliance. Please try again.", "error")
    else:
        flash("Appliance deleted.", "success")
    return redirect(url_for("appliances"))


# ---------- planner ------------------------------------------------
PLANNED_SYSTEM_NAME = "My planned system"  # name given to the system created by "I installed it"


def appliance_dicts(items):  # Appliance rows -> the plain dicts sizing.load_summary expects
    return [{"power_w": a.power_w, "quantity": a.quantity,
             "hours_day": a.hours_day, "hours_night": a.hours_night} for a in items]


def latest_plan():  # the logged-in user's most recent plan, or None
    return (Plan.query.filter_by(user_id=g.user.id)  # ownership filter
            .order_by(Plan.created_at.desc(), Plan.id.desc()).first())  # newest first


def compute_plan(plan, items):  # the planner maths for one plan, used by the result page AND by install
    """Return (town, summary, result, error). error is a message when the town can't be used."""
    town = api_client.get_town(plan.place_id)  # dict, {} (invalid) or None (API failed)
    if town is None:  # Open-Meteo down or slow
        return None, None, None, "The weather service is not responding. Please try again in a minute."
    if not town:  # the saved id is no longer a valid Lebanese town
        return None, None, None, "This plan's town is not valid any more. Choose your town again."
    summary = sizing.load_summary(appliance_dicts(items))  # daily, night and peak load
    psh = api_client.get_winter_sun_hours(town["lat"], town["lon"])  # always a number (fallback inside)
    result = sizing.suggest_system(e_day=summary["e_day"], e_night=summary["e_night"],
                                   peak_kw=summary["peak_kw"], psh_winter=psh,
                                   autonomy_days=plan.autonomy_days, has_grid=plan.has_grid,
                                   panel_w=plan.panel_w)  # server recomputes (A06); names = no order mistakes
    return town, summary, result, None


def can_save_as_system(result):  # can "I installed this" save the suggestion as a normal system?
    """True only if the suggestion fits the same limits as Elia's system form, so the owner can edit it later."""
    low_kw, high_kw, _ = SYSTEM_RANGES["panel_kw"]  # 0.1 .. 50 kW
    _, high_kwh, _ = SYSTEM_RANGES["battery_kwh"]  # .. 100 kWh
    return (result["inverter_kw"] is not None  # above 12 kW we don't suggest one standard inverter
            and low_kw <= result["installed_kwp"] <= high_kw  # e.g. 80 kW or 0 kW is refused
            and result["battery_kwh"] <= high_kwh)


@app.route("/api/towns")  # GET /api/towns?q=jou -> JSON list for the planner's town search box
@limiter.limit("30 per minute")  # same Open-Meteo search as /search, same limit
@login_required  # only the planner uses it
def api_towns():
    errors, query = validate_search(request.args)  # same rules as /search (2-60 characters, allowed letters)
    if errors:  # invalid input -> no API call
        return {"error": errors["q"], "towns": []}, 400  # Flask turns a dict into JSON
    towns = api_client.search_towns(query)  # list, [] or None
    if towns is None:  # Open-Meteo failed
        return {"error": "The weather service is not responding. Please try again.", "towns": []}, 503
    return {"towns": [{"id": t["id"], "name": t["name"], "region": t["region"] or "Lebanon"}
                      for t in towns]}  # only the fields the page needs


@app.route("/planner", methods=["GET", "POST"])  # GET = form, POST = save the inputs
@login_required
def planner():
    items = my_appliances()  # the planner's input
    if not items:  # nothing to size yet
        flash("Add your appliances before creating a solar plan.", "error")
        return redirect(url_for("appliances"))
    plan = latest_plan()  # the plan we update (one plan per user, so the table doesn't grow forever)
    if request.method == "POST":
        errors, values = validate_plan(request.form)  # check every field
        if not errors:  # the id is a whole number -> does the town exist and is it in Lebanon?
            town = api_client.get_town(values["place_id"])
            if town is None:  # API down
                flash("The weather service is not responding. Please try again.", "error")
                return render_template("planner.html", appliances=items,
                                       plan_data=request.form, errors={}), 503
            if not town:  # {} -> unknown id or outside Lebanon
                errors["place_id"] = "Choose your town from the suggestions."
        if errors:
            return render_template("planner.html", appliances=items,
                                   plan_data=request.form, errors=errors), 400
        if plan is None:  # first plan for this user
            plan = Plan(user_id=g.user.id)  # owner from the session
            db.session.add(plan)
        for field, value in values.items():  # copy the cleaned inputs onto the row
            setattr(plan, field, value)
        plan.created_at = utc_now()  # "saved at" = now, so the newest plan is always this one
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not save planner inputs")
            flash("Could not save your plan. Please try again.", "error")
            return render_template("planner.html", appliances=items,
                                   plan_data=request.form, errors={}), 500
        add_notification(g.user.id, "plan_ready", "Your suggested solar system is ready.",  # once per plan
                         url_for("planner_result"), f"plan_ready:plan{plan.id}")  # same key again -> ignored
        return redirect(url_for("planner_result"))  # results are recomputed there, never stored
    plan_data = {"place_id": "", "town_name": "", "autonomy_days": "1", "has_grid": "yes", "panel_w": "550"}  # defaults
    if plan:  # show the previous inputs again
        town = api_client.get_town(plan.place_id) or {}  # only to show the town's name in the box
        plan_data = {"place_id": plan.place_id if town else "", "town_name": town.get("name", ""),
                     "autonomy_days": str(plan.autonomy_days), "has_grid": "yes" if plan.has_grid else "no",
                     "panel_w": str(plan.panel_w)}  # strings, like request.form, so the template compares one way
    return render_template("planner.html", appliances=items, plan_data=plan_data, errors={})


@app.route("/planner/result")  # GET: load calculation + suggested system
@login_required
def planner_result():
    plan = latest_plan()
    if plan is None:
        flash("Fill in the planner first.", "error")
        return redirect(url_for("planner"))
    items = my_appliances()
    if not items:
        flash("Add your appliances before viewing a plan.", "error")
        return redirect(url_for("appliances"))
    town, summary, result, error = compute_plan(plan, items)  # same code as install
    can_install = not error and can_save_as_system(result)  # hide the install button when it would be refused
    return render_template("planner_result.html", plan=plan, town=town, appliances=items,
                           summary=summary, result=result, error=error,
                           can_install=can_install), (503 if error else 200)


@app.route("/planner/install", methods=["POST"])  # "I installed this -> save as my system"
@login_required
def planner_install():
    plan = latest_plan()
    items = my_appliances()
    if plan is None or not items:
        flash("Fill in the planner first.", "error")
        return redirect(url_for("planner"))
    town, summary, result, error = compute_plan(plan, items)  # recompute: never trust numbers from the browser
    if error:
        flash(error, "error")
        return redirect(url_for("planner_result"))
    if not can_save_as_system(result):  # over 12 kW inverter, panels outside 0.1-50 kW, or battery over 100 kWh
        flash("This system is outside what we can save (inverter up to 12 kW, 0.1 to 50 kW of panels, "
              "battery up to 100 kWh). Please ask a certified installer.", "error")
        return redirect(url_for("planner_result"))
    existing = SolarSystem.query.filter_by(user_id=g.user.id, name=PLANNED_SYSTEM_NAME,
                                           place_id=plan.place_id,
                                           panel_kw=result["installed_kwp"]).first()  # same plan already saved?
    if existing:  # double click or second visit -> don't create a copy
        flash("This planned system is already in your systems.", "success")
        return redirect(url_for("system_detail", system_id=existing.id))
    if len(g.user.systems) >= MAX_SYSTEMS:  # same limit as Elia's "Add a system"
        flash(f"You can have at most {MAX_SYSTEMS} systems.", "error")
        return redirect(url_for("systems"))
    system = SolarSystem(user_id=g.user.id, place_id=plan.place_id, name=PLANNED_SYSTEM_NAME,
                         panel_kw=result["installed_kwp"], battery_kwh=result["battery_kwh"],
                         tilt=30, azimuth=0)  # 30° facing south: the usual Lebanese installation (editable later)
    db.session.add(system)
    g.user.has_solar = True  # the user now owns a system
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not save planned system")
        flash("Could not save your solar system. Please try again.", "error")
        return redirect(url_for("planner_result"))
    flash("Your solar system was added. Edit its tilt and direction if they differ.", "success")
    return redirect(url_for("system_detail", system_id=system.id))  # straight to its forecast

# ---------- production log  --------------------------------
UNDERPERFORM_RATIO = 0.75  # under 75% of the estimate = "check or clean the panels" (project plan)
LOG_PAGE_SIZE = 60  # show the latest 60 readings


def lebanon_today():  # today's date in Beirut (the server on Render runs in UTC)
    return datetime.now(LEBANON).date()  # Charbel's LEBANON time zone (tzdata is in requirements.txt)


def estimates_by_date(system, town):  # {"2026-11-20": 12.3, ...} for the last 7 days and the next 3
    """Estimated kWh per day from the same forecast maths as the system page; {} if the API failed."""
    if not town:  # unknown town or API down
        return {}
    forecast = api_client.get_forecast(town["lat"], town["lon"], system.tilt, system.azimuth, past_days=7)
    if not forecast:  # None (API failed) or [] (invalid inputs)
        return {}
    daily = solar.daily_kwh(solar.hourly_kwh(forecast, system.panel_kw))  # same formula as the forecast page
    return {day["date"]: day["kwh"] for day in daily}


def get_own_log(log_id):  # a reading belongs to the user through its system
    log = db.session.get(ProductionLog, log_id)
    if log is None:
        abort(404)
    if log.system.user_id != g.user.id:  # log -> system -> owner
        app.logger.warning("User %s was refused log %s", g.user.id, log_id)
        abort(403)
    return log


@app.route("/systems/<int:system_id>/logs", methods=["GET", "POST"])  # GET = list, POST = add a reading
@login_required
def system_logs(system_id):
    system = get_own_system(system_id)  # Elia's helper: 404 / 403
    today = lebanon_today()
    errors, form_data, status = {}, {}, 200
    if request.method == "POST":
        errors, values = validate_log(request.form, today)
        form_data = request.form  # show what was typed if there is an error
        if not errors:
            db.session.add(ProductionLog(system_id=system.id, **values))  # system id from the URL (already owner-checked)
            try:
                db.session.commit()
            except IntegrityError:  # UNIQUE(system_id, date): this day already has a reading
                db.session.rollback()  # Week 10: undo the failed write
                errors["date"] = "You already logged this day. Delete the old reading first."
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Could not save production log")
                errors["form"] = "Could not save the reading. Please try again."
            else:
                flash("Reading saved.", "success")
                return redirect(url_for("system_logs", system_id=system.id))  # Post/Redirect/Get
        status = 400 if errors else 200
    town = api_client.get_town(system.place_id) or None  # only to name the town and get coordinates
    estimates = estimates_by_date(system, town)  # {} if the API failed -> "no estimate" in the table
    logs = (ProductionLog.query.filter_by(system_id=system.id)
            .order_by(ProductionLog.date.desc()).limit(LOG_PAGE_SIZE).all())  # newest first
    rows = []  # one row per reading, with the estimate and accuracy when we have one
    for log in logs:
        estimate = estimates.get(log.date.isoformat())  # None for days older than 7 days
        in_progress = log.date >= today  # today is not finished: a partial reading vs a full-day estimate is unfair
        accuracy = (round(log.actual_kwh / estimate * 100)  # % of the estimate
                    if estimate and not in_progress else None)
        rows.append({"log": log, "estimate": estimate, "accuracy": accuracy, "in_progress": in_progress,
                     "low": accuracy is not None and accuracy < UNDERPERFORM_RATIO * 100})
    compared = [r["accuracy"] for r in rows if r["accuracy"] is not None]  # readings we could compare
    average = round(sum(compared) / len(compared)) if compared else None  # average accuracy
    return render_template("system_logs.html", system=system, town=town, rows=rows, average=average,
                           errors=errors, form_data=form_data, today=today.isoformat(),
                           api_failed=bool(town) and not estimates,
                           low_limit=round(UNDERPERFORM_RATIO * 100)), status


@app.route("/logs/<int:log_id>/delete", methods=["POST"])
@login_required
def log_delete(log_id):
    log = get_own_log(log_id)  # 404 / 403 through the system's owner
    system_id = log.system_id  # remember where to go back
    try:
        db.session.delete(log)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not delete production log")
        flash("Could not delete the reading. Please try again.", "error")
    else:
        flash("Reading deleted.", "success")
    return redirect(url_for("system_logs", system_id=system_id))

# ---------- notifications page  -----------------------------
# Elia's engine (check_events) CREATES notifications; this section shows and manages them.
NOTIFICATION_PAGE_SIZE = 100  # newest 100 only


def add_notification(user_id, kind, message, link, event_key):  # create one notification, never twice
    """Save a notification; return False if this event was already stored (UNIQUE(user_id, event_key))."""
    db.session.add(Notification(user_id=user_id, type=kind, message=message, link=link, event_key=event_key))
    try:
        db.session.commit()
        return True
    except IntegrityError:  # same user + same event_key already exists -> duplicate blocked
        db.session.rollback()  # Week 10: undo, the session stays usable
        return False
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not save notification")
        return False


def get_own_notification(notification_id):
    notification = db.session.get(Notification, notification_id)
    if notification is None:
        abort(404)
    if notification.user_id != g.user.id:
        app.logger.warning("User %s was refused notification %s", g.user.id, notification_id)
        abort(403)
    return notification


def safe_link(link):  # only our own pages: "/systems/5" yes, "https://evil.com" or "//evil.com" no
    return link if link and link.startswith("/") and not link.startswith("//") else None


@app.route("/notifications")
@login_required
def notifications():
    items = (Notification.query.filter_by(user_id=g.user.id)  # only mine
             .order_by(Notification.created_at.desc(), Notification.id.desc())
             .limit(NOTIFICATION_PAGE_SIZE).all())
    unread = sum(1 for n in items if not n.is_read)
    return render_template("notifications.html", notifications=items, unread=unread, safe_link=safe_link)


@app.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def notification_read(notification_id):
    notification = get_own_notification(notification_id)  # 404 / 403
    notification.is_read = True
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not mark notification read")
        flash("Could not update the notification. Please try again.", "error")
    return redirect(url_for("notifications"))


@app.route("/notifications/read-all", methods=["POST"])
@login_required
def notifications_read_all():
    try:
        (Notification.query.filter_by(user_id=g.user.id, is_read=False)  # only MY unread ones
         .update({"is_read": True}))  # one UPDATE query for all of them
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not mark all notifications read")
        flash("Could not update the notifications. Please try again.", "error")
    else:
        flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications"))


@app.route("/notifications/<int:notification_id>/delete", methods=["POST"])
@login_required
def notification_delete(notification_id):
    notification = get_own_notification(notification_id)
    try:
        db.session.delete(notification)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Could not delete notification")
        flash("Could not delete the notification. Please try again.", "error")
    else:
        flash("Notification deleted.", "success")
    return redirect(url_for("notifications"))

# ---------- profile + preferences  ------------------------
@app.route("/profile", methods=["GET", "POST"])  # GET = summary + form, POST = save preferences
@login_required
def profile():
    if request.method == "POST":
        mode = request.form.get("has_solar", "")  # "yes" = I own a system, "no" = I'm planning
        if mode not in ("yes", "no"):  # allow-list: anything else is a tampered form
            flash("Choose whether you already have a solar system.", "error")
            return redirect(url_for("profile"))
        g.user.has_solar = mode == "yes"  # same meaning as the welcome question
        g.user.notify_weather = request.form.get("notify_weather") == "on"  # an unticked checkbox sends nothing -> False
        g.user.notify_performance = request.form.get("notify_performance") == "on"
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not save profile")
            flash("Could not save your preferences. Please try again.", "error")
        else:
            flash("Preferences saved.", "success")
        return redirect(url_for("profile"))  # Post/Redirect/Get: refresh won't send the form again
    counts = {  # small summary; every count only looks at this user's rows
        "systems": SolarSystem.query.filter_by(user_id=g.user.id).count(),
        "appliances": Appliance.query.filter_by(user_id=g.user.id).count(),
        "unread": Notification.query.filter_by(user_id=g.user.id, is_read=False).count(),
    }
    return render_template("profile.html", user=g.user, counts=counts, has_plan=latest_plan() is not None)

# ---------- notification engine (Elia) -----------------------------
# Creates notifications automatically; Christ's page (above) shows and manages them.
CHECK_EVERY = timedelta(hours=3)  # check each user at most every 3 hours (forecasts change slowly)
LOG_REMINDER_DAYS = 3  # remind when a system has no reading for 3 days
MIN_DAYS_FOR_UNDERPERFORM = 3  # need 3 compared days: one bad reading is not a trend


def weather_events(user, system, town, today, link):  # sunny / cloudy tomorrow + best day, for one system
    """Return how many new weather notifications were saved for this system."""
    production = system_production(town["lat"], town["lon"],  # Charbel's function: same numbers as the system page
                                   system.panel_kw, system.tilt, system.azimuth)
    if not production or not production["daily"]:  # None = API failed, [] = no data -> nothing to say
        return 0
    days = {day["date"]: day for day in production["daily"]}  # "2026-12-05" -> {"kwh": ..., "sky": ...}
    tomorrow = (today + timedelta(days=1)).isoformat()  # e.g. "2026-12-05"
    nxt = days.get(tomorrow)  # tomorrow's estimate, or None
    made = 0  # count of new notifications
    if nxt and nxt["sky"] == "sunny":  # sky_labels: >= 80% of the best day AND above the winter floor
        window = production["best_window"]  # best 4 hours that haven't finished yet
        when = (f" Best time: {window['start']}-{window['end']}."  # add the window if it is tomorrow
                if window and window["date"] == tomorrow else "")
        made += add_notification(user.id, "sunny_day",  # Christ's helper: False if already stored
                                 f"Sunny tomorrow for {system.name}: about {nxt['kwh']} kWh.{when}",
                                 link, f"sunny:{tomorrow}:system{system.id}")  # one per system per day
    elif nxt and nxt["sky"] == "cloudy":  # below half of a normal day
        made += add_notification(user.id, "cloudy_day",
                                 f"Cloudy tomorrow for {system.name}: only about {nxt['kwh']} kWh. "
                                 "Move heavy appliances to a sunnier day if you can.",
                                 link, f"cloudy:{tomorrow}:system{system.id}")
    best = production["best_day"]  # best of today and the next days (or None)
    already_told = best and nxt and best["date"] == tomorrow and nxt["sky"] == "sunny"  # same news as above
    if best and best["date"] > today.isoformat() and not already_told:  # a FUTURE best day, not repeated
        made += add_notification(user.id, "best_day",
                                 f"Best day for heavy appliances with {system.name}: "
                                 f"{best['date']} (about {best['kwh']} kWh).",
                                 link, f"best:{best['date']}:system{system.id}")
    return made


def performance_events(user, system, town, today):  # low production + missing readings, for one system
    """Return how many new performance notifications were saved for this system."""
    made = 0
    logs_link = url_for("system_logs", system_id=system.id)  # Christ's production log page
    estimates = estimates_by_date(system, town)  # Christ's function: {"2026-12-01": 12.3, ...}, {} if the API failed
    week_ago = today - timedelta(days=7)  # look at the last 7 finished days
    recent = (ProductionLog.query  # this system's readings only
              .filter(ProductionLog.system_id == system.id,
                      ProductionLog.date >= week_ago, ProductionLog.date < today)  # today isn't finished
              .all())
    ratios = [log.actual_kwh / estimates[log.date.isoformat()]  # measured / estimated (1.0 = as expected)
              for log in recent if estimates.get(log.date.isoformat())]  # skip days with no (or zero) estimate
    if len(ratios) >= MIN_DAYS_FOR_UNDERPERFORM:  # enough days to call it a trend
        average = sum(ratios) / len(ratios)  # average accuracy
        if average < UNDERPERFORM_RATIO:  # under 75%, the same limit as the log page
            year, week, _ = today.isocalendar()  # e.g. (2026, 49, 5)
            made += add_notification(user.id, "underperform",
                                     f"{system.name} produced only {round(average * 100)}% of the estimate "
                                     "this week. Check or clean the panels.",
                                     logs_link, f"underperform:{year}-W{week:02d}:system{system.id}")  # once a week
    last = (ProductionLog.query.filter_by(system_id=system.id)  # the newest reading, or None
            .order_by(ProductionLog.date.desc()).first())
    if last is None or (today - last.date).days >= LOG_REMINDER_DAYS:  # never logged, or 3+ days ago
        since = last.date.isoformat() if last else "never"  # part of the key: ONE reminder per gap
        message = (f"No production reading for {system.name} since {since}. Add your inverter's kWh."
                   if last else f"Add a first production reading for {system.name} to compare it with the estimate.")
        made += add_notification(user.id, "log_reminder", message,
                                 logs_link, f"logremind:{since}:system{system.id}")
    return made


def check_events(user):  # the whole check for one user
    """Create the user's notifications, at most every 3 hours; return how many new ones were saved."""
    now = utc_now()  # naive UTC, same as the column (models.py)
    if user.last_checked_at and now - user.last_checked_at < CHECK_EVERY:  # checked recently
        return 0  # nothing to do: no API calls, no queries
    user.last_checked_at = now  # mark it FIRST, so a second tab doesn't run the same check
    db.session.commit()  # save the time
    if not (user.notify_weather or user.notify_performance):  # both preferences off (profile page)
        return 0
    today = lebanon_today()  # Lebanese date (Render's clock is UTC)
    created = 0
    for system in SolarSystem.query.filter_by(user_id=user.id).all():  # only this user's systems (max 10)
        town = api_client.get_town(system.place_id)  # cached 24 h; None or {} if unavailable
        if not town:  # can't compute anything for this system right now
            continue
        if user.notify_weather:  # "Weather" preference
            created += weather_events(user, system, town, today, url_for("system_detail", system_id=system.id))
        if user.notify_performance:  # "Performance" preference
            created += performance_events(user, system, town, today)
    return created


@app.before_request  # registered after load_current_user, so g.user is already set
def run_notification_check():  # run the engine quietly while the user browses
    if g.get("user") is None or request.method != "GET":  # logged out, or a form submission
        return
    if request.endpoint in (None, "static", "api_towns"):  # 404s, CSS files, the planner's JSON search
        return
    try:  # a failing check must NEVER break the page the user asked for
        check_events(g.user)
    except Exception:  # any error: API, database, our code (broad on purpose here)
        db.session.rollback()  # leave the session clean for the page
        app.logger.exception("Notification check failed for user %s", g.user.id)  # details in the log only


# ---------- region banner ---------------------------------
COAST_MAX_ELEVATION = 200  # metres: below this a town is "on the coast" (Charbel's rule)


def banner_scene(town):  # which drawn landscape to show for a town (used by _region_banner.html)
    """Return one of: city, plain, coast, south_coast, south_hills, cedars, mountain."""
    region = (town.get("region") or "").lower()  # e.g. "mount lebanon" ("" if missing)
    elevation = town.get("elevation")  # metres, or None if Open-Meteo didn't send it
    if "beirut" in region or "beyrouth" in region:  # the capital: skyline by the sea
        return "city"
    if any(word in region for word in ("beqaa", "bekaa", "baalbek", "hermel")):  # inland plain
        return "plain"
    on_coast = elevation is None or elevation < COAST_MAX_ELEVATION  # unknown height -> coast (most towns searched are)
    if any(word in region for word in ("south", "sud", "nabat")):  # South / Nabatieh: hills and olive trees
        return "south_coast" if on_coast else "south_hills"
    if on_coast:  # Jounieh, Byblos, Batroun, Tripoli...: sea in front of the mountains
        return "coast"
    if any(word in region for word in ("north", "nord", "akkar")):  # Bcharre, Ehden...: cedars
        return "cedars"
    return "mountain"  # Mount Lebanon villages above 200 m: no sea


app.jinja_env.globals["banner_scene"] = banner_scene  # lets templates call banner_scene(town)


# ---------- error pages and security headers (Week 11, A09/A10) -----
@app.errorhandler(CSRFError)  # missing, wrong or expired csrf_token
def handle_csrf_error(e):
    app.logger.warning("CSRF failure on %s: %s", request.path, e.description)  # log it (no token in the log)
    return render_template("error.html", code=400, title="This form expired",  # friendly page, no details
                           message="Please go back, refresh the page and try again."), 400


@app.errorhandler(403)  # abort(403): someone else's system, appliance, log...
def forbidden(e):
    return render_template("error.html", code=403, title="Not allowed",
                           message="This page belongs to another account."), 403


@app.errorhandler(404)  # unknown page or id
def not_found(e):
    return render_template("error.html", code=404, title="Page not found",
                           message="This page doesn't exist or was deleted."), 404


@app.errorhandler(429)  # a @limiter.limit was exceeded
def too_many_requests(e):
    app.logger.warning("Rate limit hit on %s from %s", request.path, get_remote_address())  # possible attack
    return render_template("error.html", code=429, title="Too many attempts",
                           message="Please wait a minute and try again."), 429


@app.errorhandler(500)  # an unexpected error in our code
def server_error(e):
    db.session.rollback()  # clean any half-done database transaction (Week 11 slide)
    app.logger.error("500 on %s: %s", request.path, getattr(e, "original_exception", e))  # details in the log only
    return render_template("error.html", code=500, title="Something went wrong",
                           message="Please try again in a minute."), 500  # never a stack trace for the visitor


@app.after_request  # runs after every route, just before the response leaves
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"  # the browser must trust our Content-Type (no guessing)
    response.headers["X-Frame-Options"] = "DENY"  # no other site can show our pages in a frame (clickjacking)
    response.headers["Referrer-Policy"] = "same-origin"  # our URLs are not sent to other sites
    if ON_RENDER:  # HTTPS exists only on the live site
        response.headers["Strict-Transport-Security"] = "max-age=31536000"  # HSTS: always use HTTPS for a year
    return response


if __name__ == "__main__":  # only for "python app.py"; Render uses gunicorn and skips this
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")  # debug only when asked for (Week 11 slide)
