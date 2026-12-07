import hmac
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash


BASE_DIR = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("ALLOCATION_DATABASE", BASE_DIR / "allocation.db"))
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("ALLOCATION_SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("FLASK_HTTPS", "0") == "1",
    MAX_CONTENT_LENGTH=16 * 1024,
)

WEEKDAY_ORDER = """
    CASE s.day
        WHEN 'Monday' THEN 1 WHEN 'Tuesday' THEN 2 WHEN 'Wednesday' THEN 3
        WHEN 'Thursday' THEN 4 WHEN 'Friday' THEN 5 WHEN 'Saturday' THEN 6
        WHEN 'Sunday' THEN 7 ELSE 8
    END, s.start_time, s.id
"""
MAX_SQLITE_ID = 2**63 - 1


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'tutor'))
        );
        CREATE TABLE IF NOT EXISTS tutorial_slots (
            id INTEGER PRIMARY KEY,
            unit_code TEXT NOT NULL,
            unit_name TEXT NOT NULL,
            day TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            room TEXT NOT NULL,
            max_tutors INTEGER NOT NULL DEFAULT 1 CHECK (max_tutors BETWEEN 1 AND 5)
        );
        CREATE TABLE IF NOT EXISTS allocations (
            id INTEGER PRIMARY KEY,
            slot_id INTEGER NOT NULL REFERENCES tutorial_slots(id) ON DELETE CASCADE,
            tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            assigned_at TEXT NOT NULL,
            UNIQUE (slot_id, tutor_id)
        );
        """
    )
    count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        users = [
            ("Department Admin", "admin@example.edu", generate_password_hash("AdminDemo!234"), "admin"),
            ("Alex Chen", "alex@example.edu", generate_password_hash("TutorDemo!234"), "tutor"),
            ("Sam Patel", "sam@example.edu", generate_password_hash("TutorDemo!234"), "tutor"),
            ("Jordan Lee", "jordan@example.edu", generate_password_hash("TutorDemo!234"), "tutor"),
        ]
        db.executemany(
            "INSERT INTO users (full_name, email, password_hash, role) VALUES (?, ?, ?, ?)", users
        )
        slots = [
            ("COMP101", "Introduction to Programming", "Monday", "09:00", "10:00", "B201", 1),
            ("COMP101", "Introduction to Programming", "Tuesday", "11:00", "12:00", "B204", 1),
            ("DATA202", "Data and Society", "Wednesday", "14:00", "15:00", "C110", 1),
            ("INFO150", "Digital Systems", "Thursday", "10:00", "11:00", "A305", 1),
            ("MATH110", "Discrete Mathematics", "Monday", "09:30", "10:30", "B209", 1),
        ]
        db.executemany(
            """INSERT INTO tutorial_slots
               (unit_code, unit_name, day, start_time, end_time, room, max_tutors)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            slots,
        )
        db.commit()
    db.close()


def csrf_token():
    token = session.get("csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def load_user_and_protect_posts():
    if request.method == "POST":
        submitted = request.form.get("csrf_token", "").encode("utf-8")
        expected = session.get("csrf_token", "")
        if not expected or not hmac.compare_digest(submitted, expected.encode("utf-8")):
            abort(400, description="The form expired. Reload the page and try again.")

    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        g.user = get_db().execute(
            "SELECT id, full_name, role FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if g.user is None:
            session.clear()


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'self'"
    )
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store"
    return response


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if g.user["role"] != "admin":
            abort(403)
        return view(*args, **kwargs)

    return wrapped


@app.route("/", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT id, password_hash FROM users WHERE email = ?", (email,)
        ).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["csrf_token"] = secrets.token_urlsafe(32)
            return redirect(url_for("dashboard"))
        flash("Email or password was not recognised.", "error")
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/dashboard")
@login_required
def dashboard():
    db = get_db()
    if g.user["role"] == "admin":
        slots = db.execute(
            """SELECT s.id, s.unit_code, s.unit_name, s.day, s.start_time, s.end_time,
                      s.room, s.max_tutors, COUNT(a.id) AS assigned_count
               FROM tutorial_slots s LEFT JOIN allocations a ON a.slot_id = s.id
               GROUP BY s.id ORDER BY """ + WEEKDAY_ORDER
        ).fetchall()
        staffed = sum(slot["assigned_count"] >= slot["max_tutors"] for slot in slots)
        return render_template("dashboard.html", slots=slots, staffed=staffed)

    my_allocations = db.execute(
        """SELECT s.id, s.unit_code, s.unit_name, s.day, s.start_time, s.end_time, s.room
           FROM allocations a JOIN tutorial_slots s ON s.id = a.slot_id
           WHERE a.tutor_id = ? ORDER BY """ + WEEKDAY_ORDER,
        (g.user["id"],),
    ).fetchall()
    return render_template("dashboard.html", my_allocations=my_allocations)


@app.post("/trainers")
@admin_required
def create_trainer():
    name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not (1 <= len(name) <= 100 and len(email) <= 254
            and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
            and 8 <= len(password) <= 128):
        flash("Enter a name, valid email and password of at least 8 characters.", "error")
        return redirect(url_for("dashboard"))
    db = get_db()
    try:
        with db:
            db.execute("INSERT INTO users (full_name, email, password_hash, role) VALUES (?, ?, ?, ?)",
                       (name, email, generate_password_hash(password), "tutor"))
    except sqlite3.IntegrityError:
        flash("An account with that email already exists.", "error")
        return redirect(url_for("dashboard"))
    flash("Trainer account created. An administrator can now assign them to a session.", "success")
    return redirect(url_for("dashboard"))


@app.post("/units")
@login_required
def create_unit():
    code = request.form.get("unit_code", "").strip().upper()
    name = request.form.get("unit_name", "").strip()
    day = request.form.get("day", "")
    start = request.form.get("start_time", "")
    end = request.form.get("end_time", "")
    room = request.form.get("room", "").strip()
    maximum = request.form.get("max_tutors", type=int)
    valid_time = lambda value: re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value)
    if not (1 <= len(code) <= 30 and 1 <= len(name) <= 100 and 1 <= len(room) <= 100
            and day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
            and valid_time(start) and valid_time(end) and start < end
            and maximum is not None and 1 <= maximum <= 5):
        flash("Enter valid unit and session details. The end time must be after the start time.", "error")
        return redirect(url_for("dashboard"))
    db = get_db()
    with db:
        db.execute("""INSERT INTO tutorial_slots
                      (unit_code, unit_name, day, start_time, end_time, room, max_tutors)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (code, name, day, start, end, room, maximum))
    flash("Unit session added. An administrator can assign a trainer.", "success")
    return redirect(url_for("dashboard"))


def valid_id(value):
    return value is not None and 1 <= value <= MAX_SQLITE_ID


def get_slot_or_404(db, slot_id):
    if not valid_id(slot_id):
        abort(404)
    slot = db.execute("SELECT * FROM tutorial_slots WHERE id = ?", (slot_id,)).fetchone()
    if slot is None:
        abort(404)
    return slot


@app.get("/slots/<int:slot_id>")
@login_required
def slot_detail(slot_id):
    db = get_db()
    slot = get_slot_or_404(db, slot_id)
    if g.user["role"] != "admin":
        own_allocation = db.execute(
            "SELECT 1 FROM allocations WHERE slot_id = ? AND tutor_id = ?",
            (slot_id, g.user["id"]),
        ).fetchone()
        if own_allocation is None:
            abort(404)
        return render_template("slot_detail.html", slot=slot)

    assigned = db.execute(
        """SELECT u.id, u.full_name FROM allocations a
           JOIN users u ON u.id = a.tutor_id WHERE a.slot_id = ? ORDER BY u.full_name""",
        (slot_id,),
    ).fetchall()
    tutors = db.execute(
        """SELECT id, full_name FROM users WHERE role = ? AND id NOT IN
           (SELECT tutor_id FROM allocations WHERE slot_id = ?) ORDER BY full_name""",
        ("tutor", slot_id),
    ).fetchall()
    return render_template("slot_detail.html", slot=slot, assigned=assigned, tutors=tutors)


@app.post("/slots/<int:slot_id>/assign")
@admin_required
def assign_tutor(slot_id):
    db = get_db()
    tutor_id = request.form.get("tutor_id", type=int)
    details = url_for("slot_detail", slot_id=slot_id)
    with db:
        # Serialize allocation checks and writes across concurrent requests.
        db.execute("BEGIN IMMEDIATE")
        slot = get_slot_or_404(db, slot_id)
        tutor = valid_id(tutor_id) and db.execute(
            "SELECT id FROM users WHERE id = ? AND role = ?", (tutor_id, "tutor")
        ).fetchone()
        if not tutor:
            flash("Choose a valid tutor.", "error")
            return redirect(details)

        current_tutors = db.execute(
            "SELECT tutor_id FROM allocations WHERE slot_id = ?", (slot_id,)
        ).fetchall()
        if any(row["tutor_id"] == tutor_id for row in current_tutors):
            flash("That tutor is already assigned to this slot.", "error")
            return redirect(details)
        if len(current_tutors) >= slot["max_tutors"]:
            flash("This tutorial slot is already fully staffed.", "error")
            return redirect(details)

        overlap = db.execute(
            """SELECT 1 FROM allocations a JOIN tutorial_slots s ON s.id = a.slot_id
               WHERE a.tutor_id = ? AND s.day = ?
               AND s.start_time < ? AND s.end_time > ? LIMIT 1""",
            (tutor_id, slot["day"], slot["end_time"], slot["start_time"]),
        ).fetchone()
        if overlap:
            flash("That tutor already teaches another session at this time.", "error")
            return redirect(details)

        db.execute(
            "INSERT INTO allocations (slot_id, tutor_id, assigned_at) VALUES (?, ?, ?)",
            (slot_id, tutor_id, datetime.now(timezone.utc).isoformat()),
        )

    flash("Tutor assigned successfully.", "success")
    return redirect(details)


@app.post("/slots/<int:slot_id>/remove/<int:tutor_id>")
@admin_required
def remove_tutor(slot_id, tutor_id):
    db = get_db()
    get_slot_or_404(db, slot_id)
    if not valid_id(tutor_id):
        abort(404)
    with db:
        change = db.execute(
            "DELETE FROM allocations WHERE slot_id = ? AND tutor_id = ?", (slot_id, tutor_id)
        )
    if change.rowcount:
        flash("Tutor removed from this slot.", "success")
    else:
        flash("No matching allocation was found.", "error")
    return redirect(url_for("slot_detail", slot_id=slot_id))


@app.errorhandler(400)
def bad_request(error):
    return render_template("error.html", code=400, message=error.description), 400


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, message="You do not have permission to do that."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="That page or tutorial slot could not be found."), 404


if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
