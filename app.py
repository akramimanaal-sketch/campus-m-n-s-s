"""Flask server: routes, login tokens, and role checks. Business rules live in services.py."""
import functools
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

import jwt
from flask import Flask, g, jsonify, request, send_from_directory
from werkzeug.security import check_password_hash, generate_password_hash

import db
import services as S
from validation import HttpError, is_date, to_int


def _load_dotenv():
    """Load key=value pairs from .env if present (optional, helpful in PyCharm)."""
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.isfile(env_path):
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

# Use environment variables when set, or safe local defaults for running in PyCharm
SECRET = os.environ.get("JWT_SECRET") or secrets.token_urlsafe(32)
DOMAIN = os.environ.get("EMAIL_DOMAIN", "dah.edu.sa")
ORG_CODE = os.environ.get("ORGANIZER_CODE", "DAH-ORG-2026")

app = Flask(__name__, static_folder="public", static_url_path="")


def body():
    """Read JSON from the request body."""
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise HttpError(400, "Invalid JSON.")
    return d


def make_token(uid):
    """Create a login JWT token valid for 8 hours."""
    return jwt.encode(
        {"id": uid, "exp": datetime.now(timezone.utc) + timedelta(hours=8)},
        SECRET,
        algorithm="HS256",
    )


def auth(role=None):
    """Decorator: requires a logged-in user, and optionally a specific role ('Student' or 'Organizer')."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            try:
                tok = request.headers.get("Authorization", "").replace("Bearer ", "").strip()
                uid = jwt.decode(tok, SECRET, algorithms=["HS256"])["id"]
            except Exception:
                raise HttpError(401, "Please log in.")
            user = db.one("SELECT id, name, email, role FROM Users WHERE id=?", uid)
            if not user:
                raise HttpError(401, "Please log in.")
            if role and user["role"] != role:
                raise HttpError(403, f"Only {role}s can do this.")
            g.user = user
            return fn(*a, **k)
        return wrapper
    return deco


@app.get("/")
def index():
    return send_from_directory("public", "index.html")


# ----- Auth (FR-1) -----
@app.post("/api/auth/register")
def register():
    b = body()
    name = str(b.get("name") or "").strip()
    email = str(b.get("email") or "").strip().lower()
    pw, role = b.get("password"), b.get("role")

    if not 2 <= len(name) <= 80:
        raise HttpError(400, "Name must be 2-80 characters.")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or not (
        email.endswith("@" + DOMAIN) or email.endswith("." + DOMAIN)
    ):
        raise HttpError(400, f"Please use your university email (...{DOMAIN}).")
    if not isinstance(pw, str) or len(pw) < 8 or not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        raise HttpError(400, "Password needs 8+ characters with letters and numbers.")
    if role not in ("Student", "Organizer"):
        raise HttpError(400, "Choose Student or Organizer.")
    if role == "Organizer" and b.get("organizer_code") != ORG_CODE:
        raise HttpError(403, "Invalid organizer code.")

    try:
        uid = db.run(
            "INSERT INTO Users(name, email, password_hash, role) VALUES(?, ?, ?, ?)",
            name, email, generate_password_hash(pw), role,
        ).lastrowid
    except sqlite3.IntegrityError:
        raise HttpError(409, "That email is already registered.")
    return jsonify(token=make_token(uid), user=dict(id=uid, name=name, email=email, role=role)), 201


@app.post("/api/auth/login")
def login():
    b = body()
    u = db.one("SELECT * FROM Users WHERE email=?", str(b.get("email") or "").strip().lower())
    if not u or not check_password_hash(u["password_hash"], str(b.get("password") or "")):
        raise HttpError(401, "Invalid email or password.")
    return jsonify(token=make_token(u["id"]), user=dict(id=u["id"], name=u["name"], email=u["email"], role=u["role"]))


# ----- Resources & Availability (FR-4, FR-11) -----
@app.get("/api/resources")
def resources():
    return jsonify(S.list_resources(include_inactive=(request.args.get("include_inactive") == "1")))


@app.post("/api/resources")
@auth("Organizer")
def add_resource():
    return jsonify(S.create_resource(g.user, body())), 201


@app.put("/api/resources/<int:rid>")
@auth("Organizer")
def edit_resource(rid):
    return jsonify(S.update_resource(g.user, rid, body()))


@app.post("/api/resources/tables/count")
@auth("Organizer")
def update_table_count():
    b = body()
    cap = to_int(b.get("capacity", 4), "Capacity must be a positive integer.") if b.get("capacity") is not None else 4
    return jsonify(S.set_table_count(g.user, b.get("parent_id"), b.get("count"), location=str(b.get("location") or ""), capacity=cap))


@app.get("/api/resources/available")
@auth()
def available_resources():
    return jsonify(S.find_available_resources(
        request.args.get("date"), request.args.get("start"), request.args.get("end"), request.args.get("type")
    ))


@app.get("/api/availability")
@auth()
def availability():
    if not is_date(request.args.get("date")):
        raise HttpError(400, "resource_id and a valid date are required.")
    return jsonify(S.availability(to_int(request.args.get("resource_id"), "resource_id is required."), request.args["date"]))


# ----- Events (FR-2, FR-3) -----
@app.get("/api/events")
def events():
    return jsonify(S.list_upcoming())


@app.get("/api/my-events")
@auth("Organizer")
def my_events():
    return jsonify(S.list_my_events(g.user))


@app.post("/api/events")
@auth("Organizer")
def add_event():
    return jsonify(S.create_event(g.user, body())), 201


@app.put("/api/events/<int:eid>")
@auth("Organizer")
def edit_event(eid):
    return jsonify(S.update_event(g.user, eid, body()))


@app.delete("/api/events/<int:eid>")
@auth("Organizer")
def remove_event(eid):
    return jsonify(S.delete_event(g.user, eid))


# ----- Reservations (FR-5, FR-6, FR-7) -----
@app.get("/api/reservations")
@auth()
def reservations():
    return jsonify(S.list_reservations(g.user))


@app.post("/api/reservations")
@auth()
def add_reservation():
    return jsonify(id=S.create_reservation(g.user, body())), 201


@app.delete("/api/reservations/<int:rid>")
@auth()
def cancel_reservation(rid):
    return jsonify(S.cancel_reservation(g.user, rid))


# ----- Organizer Booking Management (FR-8) -----
@app.get("/api/manage/reservations")
@auth("Organizer")
def manage_reservations():
    return jsonify(S.list_reservations_for_organizer(g.user))


@app.delete("/api/manage/reservations/<int:rid>")
@auth("Organizer")
def organizer_cancel_reservation(rid):
    return jsonify(S.organizer_cancel_reservation(g.user, rid))


# ----- Notifications (FR-12) -----
@app.get("/api/notifications")
@auth()
def notifications():
    return jsonify(S.list_notifications(g.user))


@app.post("/api/notifications/<int:nid>/read")
@auth()
def mark_notification_read(nid):
    return jsonify(S.mark_notification_read(g.user, nid))


@app.post("/api/notifications/read-all")
@auth()
def mark_all_notifications_read():
    return jsonify(S.mark_all_notifications_read(g.user))


# ----- Booth Designs (FR-9, FR-10, Students only) -----
@app.get("/api/designs")
@auth("Student")
def designs():
    return jsonify(S.list_designs(g.user))


@app.get("/api/designs/<int:did>")
@auth("Student")
def design(did):
    return jsonify(S.get_design(g.user, did))


@app.post("/api/designs")
@auth("Student")
def add_design():
    return jsonify(S.save_design(g.user, None, body())), 201


@app.put("/api/designs/<int:did>")
@auth("Student")
def edit_design(did):
    return jsonify(S.save_design(g.user, did, body()))


@app.delete("/api/designs/<int:did>")
@auth("Student")
def remove_design(did):
    return jsonify(S.delete_design(g.user, did))


# ----- Error Handlers -----
@app.errorhandler(HttpError)
def on_http_error(e):
    return jsonify(error=e.message, **e.extra), e.status


@app.errorhandler(404)
def on_404(e):
    return (jsonify(error="Not found."), 404) if request.path.startswith("/api") else ("Not found", 404)


@app.errorhandler(Exception)
def on_error(e):
    if hasattr(e, "code") and isinstance(e.code, int):
        return jsonify(error=getattr(e, "description", "Error")), e.code
    app.logger.exception(e)
    return jsonify(error="Unexpected server error."), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3000))
    print(f"Running on http://localhost:{port}")
    print(f"Organizer registration code: {ORG_CODE}")
    app.run(port=port)
