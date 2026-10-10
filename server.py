"""Averis integrated Flask server — production build.

Quick start (Linux / macOS):
  python3 -m venv .venv && source .venv/bin/activate
  pip install -r requirements.txt
  export AVERIS_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  python3 server.py

Quick start (Windows PowerShell):
  py -m venv .venv; .\.venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  $env:AVERIS_SECRET_KEY = (py -c "import secrets; print(secrets.token_urlsafe(48))")
  py server.py

Production (behind Nginx + HTTPS):
  gunicorn -c gunicorn.conf.py server:app

Environment variables:
  AVERIS_SECRET_KEY   — long random secret (required in production)
  AVERIS_DB_PATH      — path to SQLite file (default: averis.sqlite3 next to server.py)
  AVERIS_BASE_URL     — public base URL for email links (default: http://127.0.0.1:5000)
  AVERIS_COOKIE_SECURE— set to "1" when behind HTTPS
  AVERIS_TRIAL_DAYS   — default 14
  AVERIS_GRACE_DAYS   — default 3
  AVERIS_ADMIN_KEY    — key for /api/admin/backup (set before exposing endpoint)
  AVERIS_LIMITER_URI  — Flask-Limiter storage URI (default: memory://)
  PORT                — server port (default: 5000)
  AVERIS_HOST         — bind host (default: 127.0.0.1)
"""
from __future__ import annotations

import hashlib
import json
import logging
import logging.handlers
import os
import re
import secrets
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, g, jsonify, request, send_from_directory, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import check_password_hash, generate_password_hash

# ─────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────

BASE_DIR    = Path(__file__).resolve().parent
DB_PATH     = Path(os.environ.get("AVERIS_DB_PATH", BASE_DIR / "averis.sqlite3"))
LOG_DIR     = BASE_DIR / "logs"
BACKUP_DIR  = BASE_DIR / "backups"
SECRET_FILE = BASE_DIR / ".averis_secret"

TRIAL_DAYS         = max(0, int(os.environ.get("AVERIS_TRIAL_DAYS",  "14")))
GRACE_DAYS         = max(0, int(os.environ.get("AVERIS_GRACE_DAYS",  "3")))
COOKIE_SECURE      = os.environ.get("AVERIS_COOKIE_SECURE", "0") == "1"
MAX_BODY_BYTES     = 3 * 1024 * 1024
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_MINUTES    = 15
SCHEMA_VERSION     = 2
APP_BASE_URL       = os.environ.get("AVERIS_BASE_URL", "http://127.0.0.1:5000").rstrip("/")


def _load_secret_key() -> str:
    """Priority: env var → persisted file → generate and persist."""
    env = os.environ.get("AVERIS_SECRET_KEY", "").strip()
    if env:
        return env
    if SECRET_FILE.exists():
        return SECRET_FILE.read_text().strip()
    key = secrets.token_urlsafe(48)
    SECRET_FILE.write_text(key)
    try:
        SECRET_FILE.chmod(0o600)
    except OSError:
        pass
    return key


SECRET_KEY = _load_secret_key()

# ─────────────────────────────────────────────────────────
# Logging
# ─────────────────────────────────────────────────────────

LOG_DIR.mkdir(parents=True, exist_ok=True)
_file_handler = logging.handlers.RotatingFileHandler(
    LOG_DIR / "averis.log", maxBytes=5 * 1024 * 1024, backupCount=5
)
_file_handler.setFormatter(
    logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
)
logging.basicConfig(level=logging.INFO, handlers=[_file_handler, logging.StreamHandler()])
log = logging.getLogger("averis")

# ─────────────────────────────────────────────────────────
# Flask app
# ─────────────────────────────────────────────────────────

app = Flask(__name__, static_folder=None)
app.config.update(
    SECRET_KEY=SECRET_KEY,
    MAX_CONTENT_LENGTH=MAX_BODY_BYTES,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=COOKIE_SECURE,
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri=os.environ.get("AVERIS_LIMITER_URI", "memory://"),
)

# ─────────────────────────────────────────────────────────
# Database helpers
# ─────────────────────────────────────────────────────────

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds") if dt else None


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def connect_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db() -> None:
    with connect_db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY
        );
        CREATE TABLE IF NOT EXISTS users (
            id             TEXT PRIMARY KEY,
            email          TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash  TEXT NOT NULL,
            business_name  TEXT NOT NULL,
            created_at     TEXT NOT NULL,
            is_active      INTEGER NOT NULL DEFAULT 1,
            email_verified INTEGER NOT NULL DEFAULT 0,
            failed_logins  INTEGER NOT NULL DEFAULT 0,
            locked_until   TEXT
        );
        CREATE TABLE IF NOT EXISTS auth_tokens (
            id          TEXT PRIMARY KEY,
            user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            token_type  TEXT NOT NULL,
            token_hash  TEXT NOT NULL UNIQUE,
            expires_at  TEXT NOT NULL,
            used        INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS workspaces (
            user_id    TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            state_json TEXT,
            version    INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS subscriptions (
            user_id       TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            status        TEXT NOT NULL DEFAULT 'trial',
            trial_ends_at TEXT,
            grace_ends_at TEXT,
            updated_at    TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audit_events (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     TEXT,
            event_type  TEXT NOT NULL,
            created_at  TEXT NOT NULL,
            detail_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_audit_user_created ON audit_events(user_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_auth_tokens_hash   ON auth_tokens(token_hash);
        """)
        _run_migrations(conn)


def _run_migrations(conn: sqlite3.Connection) -> None:
    """Incremental schema migrations for databases created before this build."""
    row     = conn.execute("SELECT version FROM schema_version").fetchone()
    current = row["version"] if row else 0
    if current >= SCHEMA_VERSION:
        return
    log.info("Migrating DB schema v%d → v%d", current, SCHEMA_VERSION)

    if current < 1:
        # Add columns introduced in this build (skip if they already exist)
        for sql in [
            "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN failed_logins  INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN locked_until   TEXT",
        ]:
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass  # column already present

    if current < 2:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS auth_tokens (
                id         TEXT PRIMARY KEY,
                user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_type TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                used       INTEGER NOT NULL DEFAULT 0
            )
        """)
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_auth_tokens_hash ON auth_tokens(token_hash)"
            )
        except sqlite3.OperationalError:
            pass

    conn.execute("DELETE FROM schema_version")
    conn.execute("INSERT INTO schema_version(version) VALUES(?)", (SCHEMA_VERSION,))


def audit(conn: sqlite3.Connection, user_id: str | None, event: str, details: dict) -> None:
    conn.execute(
        "INSERT INTO audit_events(user_id,event_type,created_at,detail_json) VALUES(?,?,?,?)",
        (user_id, event, iso(now_utc()), json.dumps(details, separators=(",", ":"))),
    )

# ─────────────────────────────────────────────────────────
# Token helpers
# ─────────────────────────────────────────────────────────

def _make_token(user_id: str, token_type: str, ttl: timedelta, conn) -> str:
    """Invalidate previous tokens of this type, insert a new one, return the raw token."""
    raw = secrets.token_urlsafe(32)
    h   = hashlib.sha256(raw.encode()).hexdigest()
    conn.execute(
        "UPDATE auth_tokens SET used=1 WHERE user_id=? AND token_type=?",
        (user_id, token_type),
    )
    conn.execute(
        "INSERT INTO auth_tokens(id,user_id,token_type,token_hash,expires_at) VALUES(?,?,?,?,?)",
        (secrets.token_urlsafe(12), user_id, token_type, h, iso(now_utc() + ttl)),
    )
    return raw


def _consume_token(raw: str, token_type: str, conn) -> sqlite3.Row | None:
    """Return the token row if valid and not used/expired; mark as used."""
    h   = hashlib.sha256(raw.encode()).hexdigest()
    row = conn.execute(
        "SELECT * FROM auth_tokens WHERE token_hash=? AND token_type=? AND used=0",
        (h, token_type),
    ).fetchone()
    if not row:
        return None
    if parse_dt(row["expires_at"]) < now_utc():
        return None
    conn.execute("UPDATE auth_tokens SET used=1 WHERE id=?", (row["id"],))
    return row

# ─────────────────────────────────────────────────────────
# Backup
# ─────────────────────────────────────────────────────────

def take_backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = now_utc().strftime("%Y%m%d_%H%M%S")
    dest  = BACKUP_DIR / f"averis_{stamp}.sqlite3"
    shutil.copy2(DB_PATH, dest)
    # Prune; keep the 30 most recent
    old = sorted(BACKUP_DIR.glob("averis_*.sqlite3"))[:-30]
    for f in old:
        f.unlink(missing_ok=True)
    log.info("Backup written: %s", dest.name)
    return dest

# ─────────────────────────────────────────────────────────
# Email (stub — wire in SendGrid / Mailgun / smtplib)
# ─────────────────────────────────────────────────────────

def send_email(to: str, subject: str, body: str) -> None:
    """
    Replace this stub with your email provider before going live.
    Token URLs are logged here so local testing works without SMTP.
    """
    log.info("EMAIL → %s | %s | %.300s", to, subject, body)

# ─────────────────────────────────────────────────────────
# Subscription
# ─────────────────────────────────────────────────────────

def subscription_for(conn, user_id: str) -> dict:
    row = conn.execute("SELECT * FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return {
            "status":     "not_configured",
            "checked_at": iso(now_utc()),
            "message":    "No subscription record found.",
        }
    now       = now_utc()
    trial_end = parse_dt(row["trial_ends_at"])
    grace_end = parse_dt(row["grace_ends_at"])
    if row["status"] == "active":
        status, msg = "active", "Subscription is active."
    elif trial_end and now <= trial_end:
        status, msg = "trial", f"Trial active until {trial_end.date().isoformat()}."
    elif grace_end and now <= grace_end:
        status, msg = "grace", f"Grace period ends {grace_end.date().isoformat()}."
    else:
        status, msg = "expired", "Trial and grace period have both ended."
    return {
        "status":        status,
        "checked_at":    iso(now),
        "trial_ends_at": row["trial_ends_at"],
        "grace_ends_at": row["grace_ends_at"],
        "message":       msg,
    }


def subscription_active(conn, user_id: str) -> bool:
    """True when the account may use the app (active, trial, or grace)."""
    return subscription_for(conn, user_id)["status"] in ("active", "trial", "grace")

# ─────────────────────────────────────────────────────────
# Workspace validation
# ─────────────────────────────────────────────────────────

def valid_workspace(state) -> str | None:
    if not isinstance(state, dict):
        return "Workspace state must be a JSON object."
    expected = {
        "settings": dict, "customers": list, "products": list,
        "bills": list, "expenses": list, "payments": list,
    }
    for key, kind in expected.items():
        if key not in state or not isinstance(state[key], kind):
            return f"Field '{key}' is missing or has an invalid type."
    if len(json.dumps(state, ensure_ascii=False, allow_nan=False)) > MAX_BODY_BYTES:
        return "Workspace is too large."
    for key in ("customers", "products", "bills", "expenses", "payments"):
        if len(state[key]) > 100_000:
            return f"Too many records in '{key}'."
        ids = [str(item.get("id", "")) for item in state[key] if isinstance(item, dict)]
        if (len(ids) != len(state[key])
                or any(not v for v in ids)
                or len(ids) != len(set(ids))):
            return f"Records in '{key}' must be objects with unique non-empty IDs."
    return None

# ─────────────────────────────────────────────────────────
# Security middleware
# ─────────────────────────────────────────────────────────

def check_same_origin() -> bool:
    origin = request.headers.get("Origin")
    if not origin:
        return True  # CLI / server-to-server callers may omit Origin
    from urllib.parse import urlparse
    p = urlparse(origin)
    return p.netloc.lower() == request.host.lower() and p.scheme in ("http", "https")


@app.before_request
def security_gate():
    if request.path.startswith("/api/"):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.headers.get("X-Averis-Request") != "1" or not check_same_origin():
                return jsonify({
                    "error":   "csrf_check_failed",
                    "message": "Request origin check failed. Reload the app and retry.",
                }), 403


@app.after_request
def security_headers(response):
    csp = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "frame-ancestors 'none';"
    )
    response.headers.update({
        "Content-Security-Policy":   csp,
        "X-Content-Type-Options":    "nosniff",
        "X-Frame-Options":           "DENY",
        "Referrer-Policy":           "strict-origin-when-cross-origin",
        "Permissions-Policy":        "camera=(), microphone=(), geolocation=()",
        "Cache-Control": "no-store" if request.path.startswith("/api/") else "no-cache",
    })
    return response


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user_id = session.get("user_id")
        if not user_id:
            return jsonify({"error": "unauthorized", "message": "Please sign in."}), 401
        with connect_db() as conn:
            user = conn.execute(
                "SELECT id,email,business_name,is_active,email_verified FROM users WHERE id=?",
                (user_id,),
            ).fetchone()
        if not user or not user["is_active"]:
            session.clear()
            return jsonify({"error": "unauthorized", "message": "Account disabled."}), 401
        g.user = dict(user)
        return fn(*args, **kwargs)
    return wrapper


def user_payload(user: dict) -> dict:
    return {
        "id":             user["id"],
        "email":          user["email"],
        "business_name":  user["business_name"],
        "email_verified": bool(user.get("email_verified", 0)),
    }

# ─────────────────────────────────────────────────────────
# Routes — static
# ─────────────────────────────────────────────────────────

@app.get("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")

# ─────────────────────────────────────────────────────────
# Routes — health
# ─────────────────────────────────────────────────────────

@app.get("/api/health")
def health():
    return jsonify({
        "ok":                    True,
        "service":               "averis",
        "time":                  iso(now_utc()),
        "schema_version":        SCHEMA_VERSION,
        "secret_key_configured": bool(os.environ.get("AVERIS_SECRET_KEY")),
        "https_cookie_mode":     COOKIE_SECURE,
    })

# ─────────────────────────────────────────────────────────
# Routes — auth
# ─────────────────────────────────────────────────────────

@app.post("/api/auth/register")
@limiter.limit("5 per hour")
def register():
    body          = request.get_json(silent=True) or {}
    email         = str(body.get("email", "")).strip().lower()
    password      = str(body.get("password", ""))
    business_name = str(body.get("business_name", "")).strip()

    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return jsonify({"error": "invalid_email",         "message": "Enter a valid email address."}), 400
    if len(password) < 10 or len(password) > 200:
        return jsonify({"error": "weak_password",         "message": "Password must be 10–200 characters."}), 400
    if not business_name or len(business_name) > 120:
        return jsonify({"error": "invalid_business_name", "message": "Business name must be 1–120 characters."}), 400

    user_id   = secrets.token_urlsafe(18)
    now       = now_utc()
    trial_end = now + timedelta(days=TRIAL_DAYS)
    grace_end = trial_end + timedelta(days=GRACE_DAYS)

    try:
        with connect_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO users"
                "(id,email,password_hash,business_name,created_at,email_verified)"
                " VALUES(?,?,?,?,?,0)",
                (user_id, email,
                 generate_password_hash(password, method="scrypt"),
                 business_name, iso(now)),
            )
            conn.execute(
                "INSERT INTO workspaces(user_id,state_json,version,updated_at) VALUES(?,NULL,0,NULL)",
                (user_id,),
            )
            conn.execute(
                "INSERT INTO subscriptions"
                "(user_id,status,trial_ends_at,grace_ends_at,updated_at)"
                " VALUES(?,?,?,?,?)",
                (user_id, "trial", iso(trial_end), iso(grace_end), iso(now)),
            )
            raw = _make_token(user_id, "email_verify", timedelta(hours=24), conn)
            audit(conn, user_id, "account_registered", {"trial_days": TRIAL_DAYS})
    except sqlite3.IntegrityError:
        return jsonify({
            "error":   "email_exists",
            "message": "An account with this email already exists. Sign in instead.",
        }), 409

    send_email(
        email,
        "Verify your Averis account",
        f"Hi {business_name},\n\n"
        f"Click the link below to verify your email address (valid 24 hours):\n"
        f"{APP_BASE_URL}/api/auth/verify-email?token={raw}\n\n"
        f"If you did not create this account, ignore this message.",
    )
    session.clear()
    session.permanent = True
    session["user_id"] = user_id
    return jsonify({
        "ok":   True,
        "user": {
            "id":             user_id,
            "email":          email,
            "business_name":  business_name,
            "email_verified": False,
        },
    }), 201


@app.get("/api/auth/verify-email")
def verify_email():
    raw = request.args.get("token", "")
    with connect_db() as conn:
        row = _consume_token(raw, "email_verify", conn)
        if not row:
            return jsonify({
                "error":   "invalid_token",
                "message": "This link is invalid or has already been used.",
            }), 400
        conn.execute("UPDATE users SET email_verified=1 WHERE id=?", (row["user_id"],))
        audit(conn, row["user_id"], "email_verified", {})
    # Redirect-friendly: return a simple HTML page instead of bare JSON.
    return (
        "<html><head><title>Averis — Email Verified</title></head>"
        "<body style='font-family:system-ui;text-align:center;padding:60px'>"
        "<h2>✅ Email verified</h2>"
        "<p>Your Averis account is confirmed. "
        "<a href='/'>Return to the app</a>.</p>"
        "</body></html>"
    ), 200


@app.post("/api/auth/resend-verification")
@login_required
@limiter.limit("3 per hour")
def resend_verification():
    if g.user.get("email_verified"):
        return jsonify({"error": "already_verified", "message": "Email is already verified."}), 400
    user_id = g.user["id"]
    with connect_db() as conn:
        raw = _make_token(user_id, "email_verify", timedelta(hours=24), conn)
    send_email(
        g.user["email"],
        "Verify your Averis account",
        f"Verify your email: {APP_BASE_URL}/api/auth/verify-email?token={raw}",
    )
    return jsonify({"ok": True, "message": "Verification email sent. Check your inbox."})


@app.post("/api/auth/forgot-password")
@limiter.limit("5 per hour")
def forgot_password():
    body  = request.get_json(silent=True) or {}
    email = str(body.get("email", "")).strip().lower()
    with connect_db() as conn:
        user = conn.execute(
            "SELECT id FROM users WHERE email=? COLLATE NOCASE AND is_active=1", (email,)
        ).fetchone()
        if user:
            raw = _make_token(user["id"], "password_reset", timedelta(hours=1), conn)
            audit(conn, user["id"], "password_reset_requested", {})
            send_email(
                email,
                "Reset your Averis password",
                f"Reset your password (link valid 1 hour):\n"
                f"{APP_BASE_URL}/reset-password?token={raw}\n\n"
                f"If you did not request this, ignore this email.",
            )
    # Always return the same response — prevents email enumeration.
    return jsonify({
        "ok":      True,
        "message": "If that email is registered, a reset link has been sent.",
    })


@app.post("/api/auth/reset-password")
@limiter.limit("10 per hour")
def reset_password():
    body         = request.get_json(silent=True) or {}
    raw          = str(body.get("token", ""))
    new_password = str(body.get("password", ""))
    if len(new_password) < 10 or len(new_password) > 200:
        return jsonify({"error": "weak_password", "message": "Password must be 10–200 characters."}), 400
    with connect_db() as conn:
        row = _consume_token(raw, "password_reset", conn)
        if not row:
            return jsonify({
                "error":   "invalid_token",
                "message": "Reset link is invalid or has expired. Request a new one.",
            }), 400
        conn.execute(
            "UPDATE users SET password_hash=?, failed_logins=0, locked_until=NULL WHERE id=?",
            (generate_password_hash(new_password, method="scrypt"), row["user_id"]),
        )
        audit(conn, row["user_id"], "password_reset_completed", {})
    return jsonify({"ok": True, "message": "Password updated. You can now sign in."})


@app.post("/api/auth/login")
@limiter.limit("10 per minute; 50 per hour")
def login():
    body     = request.get_json(silent=True) or {}
    email    = str(body.get("email", "")).strip().lower()
    password = str(body.get("password", ""))
    ip       = request.remote_addr

    with connect_db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)
        ).fetchone()

        if not row or not row["is_active"]:
            log.warning("Login attempt for unknown/inactive email from %s", ip)
            return jsonify({
                "error":   "invalid_credentials",
                "message": "Email or password is incorrect.",
            }), 401

        locked_until = parse_dt(row["locked_until"])
        if locked_until and now_utc() < locked_until:
            mins = max(1, int((locked_until - now_utc()).total_seconds() / 60))
            return jsonify({
                "error":   "account_locked",
                "message": f"Account temporarily locked. Try again in {mins} minute(s).",
            }), 429

        if not check_password_hash(row["password_hash"], password):
            new_count = row["failed_logins"] + 1
            locked    = (
                iso(now_utc() + timedelta(minutes=LOCKOUT_MINUTES))
                if new_count >= MAX_LOGIN_ATTEMPTS else None
            )
            conn.execute(
                "UPDATE users SET failed_logins=?, locked_until=? WHERE id=?",
                (new_count, locked, row["id"]),
            )
            audit(conn, row["id"], "login_failed", {"attempt": new_count, "ip": ip})
            if locked:
                log.warning("Account %s locked after %d failed attempts", email, new_count)
            return jsonify({
                "error":   "invalid_credentials",
                "message": "Email or password is incorrect.",
            }), 401

        # ── Success ──
        conn.execute("UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=?", (row["id"],))
        audit(conn, row["id"], "login", {"ip": ip})

    session.clear()
    session.permanent = True
    session["user_id"] = row["id"]
    return jsonify({"ok": True, "user": user_payload(dict(row))})


@app.post("/api/auth/logout")
@login_required
def logout():
    with connect_db() as conn:
        audit(conn, session.get("user_id"), "logout", {})
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/auth/me")
@login_required
def me():
    return jsonify({"user": user_payload(g.user)})

# ─────────────────────────────────────────────────────────
# Routes — workspace
# ─────────────────────────────────────────────────────────

@app.get("/api/v1/workspace")
@login_required
def get_workspace():
    user_id = g.user["id"]
    with connect_db() as conn:
        if not subscription_active(conn, user_id):
            return jsonify({
                "error":   "subscription_expired",
                "message": "Subscription has expired. Renew to access your workspace.",
            }), 402
        row = conn.execute(
            "SELECT state_json,version,updated_at FROM workspaces WHERE user_id=?", (user_id,)
        ).fetchone()
    if not row:
        return jsonify({"error": "workspace_missing", "message": "Workspace record is missing."}), 500
    return jsonify({
        "version":    row["version"],
        "updated_at": row["updated_at"],
        "state":      json.loads(row["state_json"]) if row["state_json"] else None,
    })


@app.put("/api/v1/workspace")
@login_required
def put_workspace():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "invalid_json", "message": "Send a JSON object."}), 400

    state            = body.get("state")
    expected_version = body.get("expected_version")
    problem          = valid_workspace(state)
    if problem:
        return jsonify({"error": "invalid_workspace", "message": problem}), 400
    if (not isinstance(expected_version, int)
            or isinstance(expected_version, bool)
            or expected_version < 0):
        return jsonify({
            "error":   "invalid_version",
            "message": "expected_version must be a non-negative integer.",
        }), 400

    try:
        state_json = json.dumps(
            state, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
    except (TypeError, ValueError):
        return jsonify({
            "error":   "invalid_workspace",
            "message": "Workspace contains unsupported JSON values.",
        }), 400

    now_s   = iso(now_utc())
    user_id = g.user["id"]

    with connect_db() as conn:
        if not subscription_active(conn, user_id):
            return jsonify({
                "error":   "subscription_expired",
                "message": "Subscription expired. Renew to sync.",
            }), 402

        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT version FROM workspaces WHERE user_id=?", (user_id,)
        ).fetchone()
        if not row:
            conn.rollback()
            return jsonify({"error": "workspace_missing"}), 500

        if expected_version != row["version"]:
            conn.rollback()
            return jsonify({
                "error":           "version_conflict",
                "message":         "Server workspace changed since your last sync. "
                                   "Export a backup before retrying.",
                "current_version": row["version"],
            }), 409

        next_version = row["version"] + 1
        conn.execute(
            "UPDATE workspaces SET state_json=?,version=?,updated_at=? WHERE user_id=?",
            (state_json, next_version, now_s, user_id),
        )
        audit(conn, user_id, "workspace_saved",
              {"version": next_version, "bytes": len(state_json.encode())})

    return jsonify({"ok": True, "version": next_version, "updated_at": now_s})

# ─────────────────────────────────────────────────────────
# Routes — licence
# ─────────────────────────────────────────────────────────

@app.get("/api/v1/licence/check")
@login_required
def licence_check():
    with connect_db() as conn:
        lic = subscription_for(conn, g.user["id"])
        audit(conn, g.user["id"], "licence_checked", {"status": lic["status"]})
    return jsonify(lic)

# ─────────────────────────────────────────────────────────
# Routes — admin
# ─────────────────────────────────────────────────────────

@app.post("/api/admin/backup")
def admin_backup():
    key       = request.headers.get("X-Averis-Admin-Key", "")
    admin_key = os.environ.get("AVERIS_ADMIN_KEY", "")
    if not admin_key or not secrets.compare_digest(key, admin_key):
        return jsonify({"error": "forbidden"}), 403
    dest = take_backup()
    return jsonify({"ok": True, "backup": dest.name})

# ─────────────────────────────────────────────────────────
# Error handlers
# ─────────────────────────────────────────────────────────

@app.errorhandler(413)
def too_large(_e):
    return jsonify({
        "error":   "request_too_large",
        "message": f"Maximum request size is {MAX_BODY_BYTES // (1024*1024)} MB.",
    }), 413


@app.errorhandler(429)
def rate_limited(_e):
    return jsonify({
        "error":   "rate_limited",
        "message": "Too many requests. Please slow down.",
    }), 429


@app.errorhandler(500)
def internal_error(_e):
    log.exception("Unhandled server error")
    return jsonify({
        "error":   "internal_server_error",
        "message": "Unexpected server error. Check server logs.",
    }), 500

# ─────────────────────────────────────────────────────────
# Start-up
# ─────────────────────────────────────────────────────────

init_db()

if __name__ == "__main__":
    if not os.environ.get("AVERIS_SECRET_KEY"):
        log.warning(
            "AVERIS_SECRET_KEY is not in the environment — "
            "using persisted or auto-generated key. "
            "Set it explicitly before storing real customer data."
        )
    log.info("Averis server starting. DB: %s", DB_PATH)
    log.info("Open http://127.0.0.1:5000")
    app.run(
        host=os.environ.get("AVERIS_HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=False,
    )
