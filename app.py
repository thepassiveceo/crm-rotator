#!/usr/bin/env python3
"""CRM + short-link rotator — contacts, pipeline, stack checklist,
referrals, and your own short links.

Flask + SQLite only. Built to run on a PythonAnywhere Beginner (free) plan:
WSGI entry point, one SQLite file, no background or scheduled tasks, light
on CPU. No secrets in this file: the admin password is set by you on the
first-run setup page and stored only as a hash; the Flask secret key comes
from the SECRET_KEY environment variable or a generated file under instance/.

Web push: the app sends a OneSignal web push when a new help-desk handoff
arrives and when a new contact signs up — configured only by the
ONESIGNAL_* environment variables (see README.md). A failed push never
breaks the handoff or the signup.

The CRM half tracks your contacts, their pipeline, their Business in a Box
stack checklist, and per-tool referral counts. The rotator half serves
short links from the same app: a code fans out to one or more destinations
by weight, every visit is a 302, and every click is counted. One app, one
database, one login.

Run locally:  python app.py
Then open http://127.0.0.1:5000/
"""
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import sqlite3
import time
import urllib.request
from datetime import date
from functools import wraps

from flask import (
    Flask, g, jsonify, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("CRM_DB", os.path.join(BASE_DIR, "crm.db"))

TOOLS = [
    "Muse",
    "Namecheap",
    "Cloudflare",
    "Systeme IO",
    "ElevenLabs",
    "SnapGen",
    "Blotato",
    "Udimi",
    "TPM Rotator",
    "Synthesia",
]

STAGES = [
    ("new", "New lead"),
    ("contacted", "Contacted"),
    ("building", "Building"),
    ("customer", "Customer"),
]
STAGE_LABELS = dict(STAGES)

# The ElevenLabs help-desk agent whose failsafe handoffs we receive.
# Set this in the WSGI file (see DEPLOY-HANDOFF.md) to your own agent's
# ID — never ship another person's agent ID here. The webhook returns
# 503 while it is unset.
HELPDESK_AGENT_ID = os.environ.get("HELPDESK_AGENT_ID") or ""


def _load_or_create_secret():
    instance_dir = os.path.join(BASE_DIR, "instance")
    os.makedirs(instance_dir, exist_ok=True)
    path = os.path.join(instance_dir, "secret_key")
    if os.path.exists(path):
        with open(path, "r") as f:
            return f.read().strip()
    value = secrets.token_hex(32)
    with open(path, "w") as f:
        f.write(value)
    return value


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or _load_or_create_secret()


# ---------------------------------------------------------------- database

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        # The redirect path writes one row per click. WAL + a 5s busy
        # timeout keep a burst of simultaneous clicks from 500ing the
        # redirect with "database is locked". Click logging is still
        # wrapped in try/except (see redirect_code) — logging must
        # never break the redirect.
        g.db.execute("PRAGMA journal_mode = WAL")
        g.db.execute("PRAGMA busy_timeout = 5000")
    return g.db


@app.teardown_appcontext
def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(db):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            date_added TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'new'
        );
        CREATE TABLE IF NOT EXISTS stack (
            contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
            tool TEXT NOT NULL,
            signed_up INTEGER NOT NULL DEFAULT 0,
            verified INTEGER NOT NULL DEFAULT 0,
            joined_group INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (contact_id, tool)
        );
        CREATE TABLE IF NOT EXISTS handoffs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL UNIQUE,
            agent_id TEXT NOT NULL DEFAULT '',
            caller_name TEXT NOT NULL DEFAULT '',
            caller_email TEXT NOT NULL DEFAULT '',
            caller_question TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            transcript_json TEXT NOT NULL DEFAULT '',
            is_handoff INTEGER NOT NULL DEFAULT 0,
            handoff_reason TEXT NOT NULL DEFAULT '',
            received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            emailed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS links (
            code TEXT PRIMARY KEY,
            destinations TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rotator_clicks (
            slug TEXT NOT NULL,
            destination TEXT NOT NULL,
            ts INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_rotator_clicks_slug
            ON rotator_clicks(slug);
        """
    )
    db.commit()


with app.app_context():
    init_db(get_db())


def get_setting(db, key):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def admin_exists():
    return get_setting(get_db(), "admin_password_hash") is not None


# ---------------------------------------------------------------- auth

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not admin_exists():
            return redirect(url_for("setup"))
        if not session.get("logged_in"):
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


@app.route("/setup", methods=["GET", "POST"])
def setup():
    if admin_exists():
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        pw = request.form.get("password", "")
        pw2 = request.form.get("password2", "")
        if len(pw) < 8:
            error = "Password must be at least 8 characters."
        elif pw != pw2:
            error = "Passwords do not match."
        else:
            db = get_db()
            db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)",
                ("admin_password_hash", generate_password_hash(pw)),
            )
            db.commit()
            session["logged_in"] = True
            return redirect(url_for("index"))
    return render_template("setup.html", error=error)


@app.route("/login", methods=["GET", "POST"])
def login():
    if not admin_exists():
        return redirect(url_for("setup"))
    if session.get("logged_in"):
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        pw = request.form.get("password", "")
        hashed = get_setting(get_db(), "admin_password_hash")
        if hashed and check_password_hash(hashed, pw):
            session["logged_in"] = True
            return redirect(request.args.get("next") or url_for("index"))
        error = "Wrong password."
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------- helpers

def ensure_stack_rows(db, contact_id):
    for tool in TOOLS:
        db.execute(
            "INSERT OR IGNORE INTO stack (contact_id, tool) VALUES (?, ?)",
            (contact_id, tool),
        )
    db.commit()


def get_contact(db, contact_id):
    return db.execute(
        "SELECT * FROM contacts WHERE id = ?", (contact_id,)
    ).fetchone()


def get_stack(db, contact_id):
    rows = db.execute(
        "SELECT tool, signed_up, verified, joined_group FROM stack "
        "WHERE contact_id = ?",
        (contact_id,),
    ).fetchall()
    return {r["tool"]: dict(r) for r in rows}


# ---------------------------------------------------------------- OneSignal web push

ONESIGNAL_API_URL = "https://api.onesignal.com/notifications"


def _onesignal_config():
    """OneSignal settings, from the environment. Names only — no values here.

    ONESIGNAL_APP_ID — the OneSignal app ID.
    ONESIGNAL_REST_API_KEY — the OneSignal REST API key.
    ONESIGNAL_PLAYER_IDS — comma-separated OneSignal player IDs that get
        the push. Only these subscriptions are notified — never a broadcast,
        and never the "Subscribed Users" segment (it does not deliver to
        fresh subscriptions; player IDs deliver immediately, verified
        Nov 19, 2026). If unset, no push is sent.
    ONESIGNAL_URL — optional base URL of this CRM, the tap target for the
        notification. If unset, the notification carries no URL.
    """
    app_id = (os.environ.get("ONESIGNAL_APP_ID") or "").strip()
    api_key = (os.environ.get("ONESIGNAL_REST_API_KEY") or "").strip()
    player_ids = [
        p.strip()
        for p in (os.environ.get("ONESIGNAL_PLAYER_IDS") or "").split(",")
        if p.strip()
    ]
    base_url = (os.environ.get("ONESIGNAL_URL") or "").strip().rstrip("/")
    return app_id, api_key, player_ids, base_url


def _onesignal_url(path):
    """Tap target for a notification: the CRM base URL + path, or None."""
    _app_id, _api_key, _player_ids, base_url = _onesignal_config()
    return base_url + path if base_url else None


def send_onesignal_push(title, message, url=None):
    """Send one OneSignal web push. Best-effort: never raises.

    Returns True only if OneSignal accepted the notification: an HTTP 200
    whose body parses clean with no errors list. False otherwise (not
    configured, no player IDs, network or API failure, unparseable body,
    or a non-empty errors list). A failure is logged and the caller
    carries on — a failed push must never break a handoff insert or a
    contact signup.
    """
    app_id, api_key, player_ids, _base_url = _onesignal_config()
    if not app_id or not api_key:
        app.logger.info(
            "OneSignal push skipped: ONESIGNAL_APP_ID or "
            "ONESIGNAL_REST_API_KEY not set"
        )
        return False
    if not player_ids:
        app.logger.info("OneSignal push skipped: ONESIGNAL_PLAYER_IDS not set")
        return False
    payload = {
        "app_id": app_id,
        "include_player_ids": player_ids,
        "headings": {"en": title},
        "contents": {"en": message},
    }
    if url:
        payload["url"] = url
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(ONESIGNAL_API_URL, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    # Verified Nov 19, 2026 (see the `os` helper): OneSignal accepts
    # `Authorization: Bearer <key>` on this API; the documented `Key <key>`
    # scheme 401s on every endpoint.
    req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            raw = response.read()
    except Exception as exc:  # best-effort by design
        app.logger.warning("OneSignal push failed (%s): %s", title, exc)
        return False
    # OneSignal answers HTTP 200 even when nothing was delivered — the
    # response body carries an errors list in that case (seen when the
    # player IDs held the user-level ID instead of the Subscription ID).
    # Only a body that parses clean with no errors counts as sent.
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        app.logger.warning(
            "OneSignal push failed (%s): unparseable response", title
        )
        return False
    if not isinstance(body, dict):
        app.logger.warning(
            "OneSignal push failed (%s): unexpected response shape", title
        )
        return False
    errors = body.get("errors") or []
    if errors:
        app.logger.warning("OneSignal push rejected (%s): %s", title, errors)
        return False
    app.logger.info("OneSignal push sent: %s", title)
    return True


def _notify_handoff(fields):
    """Push for a newly stored help-desk handoff. Short and factual."""
    name = (fields.get("caller_name") or "").strip()
    question = (fields.get("caller_question") or "").strip()
    if len(question) > 120:
        question = question[:117] + "..."
    if question:
        message = "New handoff from %s: %s" % (name or "a caller", question)
    else:
        message = "New handoff from %s — check the CRM." % (name or "a caller")
    send_onesignal_push(
        "New help-desk handoff", message, url=_onesignal_url("/handoffs")
    )


def _notify_contact(name, email, contact_id):
    """Push for a newly stored contact signup. Short and factual."""
    who = (name or "").strip() or (email or "").strip()
    if who:
        message = "New contact signed up: %s." % who
    else:
        message = "New contact signed up."
    send_onesignal_push(
        "New contact signed up",
        message,
        url=_onesignal_url("/contacts/%d" % contact_id),
    )


# ---------------------------------------------------------------- pages

@app.route("/")
@login_required
def index():
    db = get_db()
    stage_counts = {
        r["stage"]: r["n"]
        for r in db.execute(
            "SELECT stage, COUNT(*) AS n FROM contacts GROUP BY stage"
        ).fetchall()
    }
    tool_counts = {
        r["tool"]: r["n"]
        for r in db.execute(
            "SELECT tool, COUNT(*) AS n FROM stack WHERE signed_up = 1 GROUP BY tool"
        ).fetchall()
    }
    total = db.execute("SELECT COUNT(*) AS n FROM contacts").fetchone()["n"]
    recent = db.execute(
        "SELECT * FROM contacts ORDER BY id DESC LIMIT 10"
    ).fetchall()
    return render_template(
        "dashboard.html",
        total=total,
        stage_counts=stage_counts,
        tool_counts=tool_counts,
        recent=recent,
        stages=STAGES,
        stage_labels=STAGE_LABELS,
        tools=TOOLS,
    )


@app.route("/contacts")
@login_required
def contacts():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    stage = request.args.get("stage") or ""
    sql = "SELECT * FROM contacts"
    clauses, params = [], []
    if q:
        clauses.append("(name LIKE ? OR email LIKE ? OR tags LIKE ?)")
        params += [f"%{q}%", f"%{q}%", f"%{q}%"]
    if stage in STAGE_LABELS:
        clauses.append("stage = ?")
        params.append(stage)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC"
    rows = db.execute(sql, params).fetchall()
    return render_template(
        "contacts.html", rows=rows, q=q, stage=stage,
        stages=STAGES, stage_labels=STAGE_LABELS,
    )


@app.route("/contacts/new", methods=["GET", "POST"])
@login_required
def contact_new():
    error = None
    if request.method == "POST":
        email = (request.form.get("email") or "").strip()
        if not email or "@" not in email:
            error = "A valid email is required."
        else:
            db = get_db()
            try:
                cur = db.execute(
                    "INSERT INTO contacts "
                    "(name, email, phone, source, date_added, tags, notes, stage) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        (request.form.get("name") or "").strip(),
                        email,
                        (request.form.get("phone") or "").strip(),
                        (request.form.get("source") or "").strip(),
                        (request.form.get("date_added") or "").strip()
                        or date.today().isoformat(),
                        (request.form.get("tags") or "").strip(),
                        (request.form.get("notes") or "").strip(),
                        (request.form.get("stage") or "new")
                        if (request.form.get("stage") or "new") in STAGE_LABELS
                        else "new",
                    ),
                )
                db.commit()
            except sqlite3.IntegrityError:
                error = "A contact with that email already exists."
                return render_template(
                    "contact_form.html", error=error,
                    stages=STAGES, contact=None,
                )
            ensure_stack_rows(db, cur.lastrowid)
            _notify_contact(
                (request.form.get("name") or "").strip(),
                email,
                cur.lastrowid,
            )
            return redirect(url_for("contact_detail", contact_id=cur.lastrowid))
    return render_template(
        "contact_form.html", error=error, stages=STAGES, contact=None,
    )


@app.route("/contacts/<int:contact_id>")
@login_required
def contact_detail(contact_id):
    db = get_db()
    contact = get_contact(db, contact_id)
    if contact is None:
        return redirect(url_for("contacts"))
    stack = get_stack(db, contact_id)
    signed = sum(1 for t in TOOLS if stack.get(t, {}).get("signed_up"))
    return render_template(
        "contact_detail.html", contact=contact, stack=stack, tools=TOOLS,
        stages=STAGES, stage_labels=STAGE_LABELS, signed=signed,
    )


@app.route("/contacts/<int:contact_id>/edit", methods=["POST"])
@login_required
def contact_edit(contact_id):
    db = get_db()
    if get_contact(db, contact_id) is None:
        return redirect(url_for("contacts"))
    stage = request.form.get("stage") or "new"
    db.execute(
        "UPDATE contacts SET name = ?, email = ?, phone = ?, source = ?, "
        "date_added = ?, tags = ?, notes = ?, stage = ? WHERE id = ?",
        (
            (request.form.get("name") or "").strip(),
            (request.form.get("email") or "").strip(),
            (request.form.get("phone") or "").strip(),
            (request.form.get("source") or "").strip(),
            (request.form.get("date_added") or "").strip()
            or date.today().isoformat(),
            (request.form.get("tags") or "").strip(),
            (request.form.get("notes") or "").strip(),
            stage if stage in STAGE_LABELS else "new",
            contact_id,
        ),
    )
    db.commit()
    return redirect(url_for("contact_detail", contact_id=contact_id))


@app.route("/contacts/<int:contact_id>/stage", methods=["POST"])
@login_required
def contact_stage(contact_id):
    db = get_db()
    if get_contact(db, contact_id) is None:
        return redirect(url_for("contacts"))
    stage = request.form.get("stage") or "new"
    if stage in STAGE_LABELS:
        db.execute(
            "UPDATE contacts SET stage = ? WHERE id = ?", (stage, contact_id)
        )
        db.commit()
    dest = request.form.get("next") or url_for(
        "contact_detail", contact_id=contact_id
    )
    return redirect(dest)


@app.route("/contacts/<int:contact_id>/delete", methods=["GET", "POST"])
@login_required
def contact_delete(contact_id):
    db = get_db()
    contact = get_contact(db, contact_id)
    if contact is None:
        return redirect(url_for("contacts"))
    if request.method == "POST":
        db.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
        db.commit()
        return redirect(url_for("contacts"))
    return render_template("contact_delete.html", contact=contact)


@app.route("/contacts/<int:contact_id>/stack", methods=["GET", "POST"])
@login_required
def contact_stack(contact_id):
    db = get_db()
    contact = get_contact(db, contact_id)
    if contact is None:
        return redirect(url_for("contacts"))
    ensure_stack_rows(db, contact_id)
    if request.method == "POST":
        for tool in TOOLS:
            key = tool.replace(" ", "_")
            db.execute(
                "UPDATE stack SET signed_up = ?, verified = ?, "
                "joined_group = ? WHERE contact_id = ? AND tool = ?",
                (
                    1 if request.form.get(f"{key}_signed") else 0,
                    1 if request.form.get(f"{key}_verified") else 0,
                    1 if request.form.get(f"{key}_joined") else 0,
                    contact_id,
                    tool,
                ),
            )
        db.commit()
        return redirect(url_for("contact_detail", contact_id=contact_id))
    stack = get_stack(db, contact_id)
    return render_template(
        "contact_stack.html", contact=contact, stack=stack, tools=TOOLS,
    )


@app.route("/pipeline")
@login_required
def pipeline():
    db = get_db()
    columns = {}
    for code, _label in STAGES:
        columns[code] = db.execute(
            "SELECT * FROM contacts WHERE stage = ? ORDER BY id DESC", (code,)
        ).fetchall()
    return render_template(
        "pipeline.html", columns=columns, stages=STAGES,
        stage_labels=STAGE_LABELS,
    )


@app.route("/referrals")
@login_required
def referrals():
    db = get_db()
    per_tool = []
    for tool in TOOLS:
        signed = db.execute(
            "SELECT c.id, c.name, c.email FROM contacts c "
            "JOIN stack s ON s.contact_id = c.id "
            "WHERE s.tool = ? AND s.signed_up = 1 ORDER BY c.email",
            (tool,),
        ).fetchall()
        verified = db.execute(
            "SELECT COUNT(*) AS n FROM stack "
            "WHERE tool = ? AND verified = 1", (tool,)
        ).fetchone()["n"]
        joined = db.execute(
            "SELECT COUNT(*) AS n FROM stack "
            "WHERE tool = ? AND joined_group = 1", (tool,)
        ).fetchone()["n"]
        per_tool.append(
            {
                "tool": tool,
                "signed": signed,
                "signed_count": len(signed),
                "verified_count": verified,
                "joined_count": joined,
            }
        )
    return render_template("referrals.html", per_tool=per_tool)


# ---------------------------------------------------------------- webhooks
# ElevenLabs help-desk handoff receiver.
#
# Chain: ElevenLabs post_call_transcription webhook -> here (stores one row
# per conversation in the handoffs table) -> poll_handoffs.py on your own
# computer (polls pending handoffs, emails each one to your own address).
# The server cannot send email itself (no SMTP on the free plan), so the
# poller lives on your computer — see poll_handoffs.py and DEPLOY-HANDOFF.md.
# On the free plan, handoffs are viewed in the CRM dashboard (/handoffs)
# instead: automatic email delivery is the upgrade path, not the free one.
#
# Signature scheme (ElevenLabs' documented scheme, as reproduced in the
# skillshub elevenlabs-webhooks-events reference — the direct docs fetch
# was policy-blocked in this environment, so the live test call in
# DEPLOY-HANDOFF.md is the final proof): the ElevenLabs-Signature header
# is "t=<unix timestamp>,v1=<hex signature>"; the signature is HMAC-SHA256
# (hex) of "<timestamp>.<raw request body>" keyed by the webhook secret
# from the ElevenLabs dashboard. v0 is accepted as well (same HMAC, tag
# only). Timestamps older than 5 minutes are rejected (replay protection).
# Always verify against the RAW request bytes — never a re-serialized body.
#
# The endpoint stores EVERY post_call_transcription from the help-desk
# agent (audit trail, one row per conversation_id) but only rows where the
# failsafe fired (is_handoff = 1) are ever emailed: the agent only asks
# for a best email and promises a follow-up when the failsafe fires, so
# routine answered calls never reach your inbox.

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _verify_elevenlabs_signature(raw_body, signature_header, secret):
    """Verify the ElevenLabs-Signature header. Returns (ok, reason)."""
    if not signature_header or not secret:
        return False, "missing signature header or secret"
    parts = {}
    for piece in signature_header.split(","):
        if "=" in piece:
            key, _, value = piece.partition("=")
            parts[key.strip()] = value.strip()
    timestamp = parts.get("t")
    signature = parts.get("v1") or parts.get("v0")
    if not timestamp or not signature:
        return False, "malformed signature header"
    try:
        ts = int(timestamp)
    except ValueError:
        return False, "bad timestamp"
    now = int(time.time())
    if ts < now - 300 or ts > now + 300:
        return False, "timestamp outside 5-minute window"
    signed_payload = timestamp + "." + raw_body.decode("utf-8")
    expected = hmac.new(
        secret.encode("utf-8"), signed_payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    try:
        ok = hmac.compare_digest(expected.lower(), signature.lower())
    except Exception:
        return False, "signature comparison failed"
    return ok, "ok" if ok else "signature mismatch"


def _turns_text(transcript):
    """Render a transcript (list of turns or plain string) as readable text."""
    if isinstance(transcript, str):
        return transcript
    if isinstance(transcript, list):
        lines = []
        for turn in transcript:
            if isinstance(turn, dict):
                role = (turn.get("role") or "").lower()
                who = "CALLER" if role in ("user", "caller") else "AGENT"
                msg = turn.get("message") or turn.get("text") or ""
                if msg:
                    lines.append(f"{who}: {msg}")
            elif isinstance(turn, str):
                lines.append(turn)
        return "\n".join(lines)
    return ""


def _extract_handoff(data):
    """Pull handoff fields out of a post_call_transcription data payload.
    Never invents values: anything not found stays an empty string."""
    transcript = data.get("transcript")
    text = _turns_text(transcript)
    analysis = data.get("analysis") or {}
    if not isinstance(analysis, dict):
        analysis = {}
    summary = analysis.get("transcript_summary") or analysis.get("call_summary") or ""
    collected = analysis.get("data_collection_results") or {}
    if not isinstance(collected, dict):
        collected = {}
    name = email = question = ""
    for key, value in collected.items():
        if value is None:
            continue
        val = str(value).strip()
        if not val:
            continue
        low = str(key).lower()
        if not name and "name" in low:
            name = val
        elif not email and "email" in low:
            email = val
        elif not question and ("question" in low or "issue" in low or "reason" in low):
            question = val
    if not email and isinstance(transcript, list):
        # Fall back to an email address spoken by the caller.
        for turn in transcript:
            if isinstance(turn, dict) and (turn.get("role") or "").lower() in (
                "user", "caller",
            ):
                match = _EMAIL_RE.search(
                    turn.get("message") or turn.get("text") or ""
                )
                if match:
                    email = match.group(0)
                    break
    if isinstance(transcript, list):
        # The agent collects name and question conversationally (no
        # data-collection fields are configured), so take the caller's
        # answer that directly follows the agent's prompt for each.
        turns = [
            t for t in transcript
            if isinstance(t, dict) and (t.get("message") or t.get("text") or "")
        ]
        for i, turn in enumerate(turns):
            role = (turn.get("role") or "").lower()
            if role not in ("agent", "assistant"):
                continue
            msg = (turn.get("message") or turn.get("text") or "").lower()
            nxt = turns[i + 1] if i + 1 < len(turns) else None
            if nxt is None or (nxt.get("role") or "").lower() not in (
                "user", "caller",
            ):
                continue
            answer = (nxt.get("message") or nxt.get("text") or "").strip()
            if not answer:
                continue
            if not name and "name" in msg and (
                "may i have" in msg or "your name" in msg
            ):
                name = answer
            elif not question and "question" in msg and (
                "your own words" in msg or "what is your question" in msg
            ):
                question = answer
    # Failsafe detection: the agent only asks for a best email and promises
    # a follow-up when the failsafe fires. Routine answered calls do neither.
    low_text = text.lower()
    markers = []
    if "follow up" in low_text:
        markers.append("follow-up promised")
    if "best email" in low_text:
        markers.append("best email asked")
    return {
        "caller_name": name,
        "caller_email": email,
        "caller_question": question,
        "summary": summary if isinstance(summary, str) else str(summary),
        "transcript_json": json.dumps(transcript, ensure_ascii=False),
        "is_handoff": 1 if markers else 0,
        "handoff_reason": "; ".join(markers),
    }


@app.route("/webhooks/elevenlabs", methods=["POST"])
def webhook_elevenlabs():
    raw = request.get_data()
    if not raw:
        return jsonify({"error": "empty body"}), 400
    secret = os.environ.get("ELEVENLABS_WEBHOOK_SECRET")
    if not secret:
        app.logger.warning("ElevenLabs webhook received but no secret configured")
        return jsonify({"error": "webhook not configured"}), 503
    if not HELPDESK_AGENT_ID:
        app.logger.warning("ElevenLabs webhook received but no agent ID configured")
        return jsonify({"error": "webhook not configured"}), 503
    ok, reason = _verify_elevenlabs_signature(
        raw, request.headers.get("ElevenLabs-Signature"), secret
    )
    if not ok:
        app.logger.warning("ElevenLabs webhook signature rejected: %s", reason)
        return jsonify({"error": "invalid signature"}), 401
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:
        return jsonify({"error": "invalid JSON"}), 400
    event_type = payload.get("type") or payload.get("event_type") or ""
    if event_type != "post_call_transcription":
        return jsonify({"received": True, "stored": False}), 200
    data = payload.get("data") or {}
    if not isinstance(data, dict):
        return jsonify({"received": True, "stored": False}), 200
    agent_id = data.get("agent_id") or payload.get("agent_id") or ""
    if agent_id != HELPDESK_AGENT_ID:
        return jsonify({"received": True, "stored": False}), 200
    conversation_id = data.get("conversation_id") or ""
    if not conversation_id:
        return jsonify({"received": True, "stored": False}), 200
    fields = _extract_handoff(data)
    db = get_db()
    cur = db.execute(
        "INSERT OR IGNORE INTO handoffs "
        "(conversation_id, agent_id, caller_name, caller_email, "
        "caller_question, summary, transcript_json, is_handoff, handoff_reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            conversation_id,
            agent_id,
            fields["caller_name"],
            fields["caller_email"],
            fields["caller_question"],
            fields["summary"],
            fields["transcript_json"],
            fields["is_handoff"],
            fields["handoff_reason"],
        ),
    )
    db.commit()
    if cur.rowcount == 1 and fields["is_handoff"]:
        _notify_handoff(fields)
    return jsonify(
        {
            "received": True,
            "stored": cur.rowcount == 1,
            "handoff": bool(fields["is_handoff"]),
        }
    ), 200


def _handoff_token_ok():
    expected = os.environ.get("HANDOFF_TOKEN") or ""
    if not expected:
        return False
    provided = request.headers.get("X-Handoff-Token") or ""
    return hmac.compare_digest(expected, provided)


@app.route("/webhooks/handoffs/pending", methods=["GET"])
def handoffs_pending():
    if not _handoff_token_ok():
        return jsonify({"error": "unauthorized"}), 401
    db = get_db()
    rows = db.execute(
        "SELECT id, conversation_id, caller_name, caller_email, "
        "caller_question, summary, transcript_json, handoff_reason, received_at "
        "FROM handoffs WHERE is_handoff = 1 AND emailed_at IS NULL "
        "ORDER BY received_at ASC"
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["transcript"] = json.loads(d.pop("transcript_json"))
        except ValueError:
            d["transcript"] = d.pop("transcript_json")
        out.append(d)
    return jsonify({"handoffs": out}), 200


@app.route("/webhooks/handoffs/mark-sent", methods=["POST"])
def handoffs_mark_sent():
    if not _handoff_token_ok():
        return jsonify({"error": "unauthorized"}), 401
    try:
        payload = request.get_json(force=True) or {}
    except Exception:
        return jsonify({"error": "invalid JSON"}), 400
    ids = payload.get("ids") or []
    ids = [int(i) for i in ids if str(i).isdigit()]
    if not ids:
        return jsonify({"marked": 0}), 200
    db = get_db()
    cur = db.execute(
        "UPDATE handoffs SET emailed_at = CURRENT_TIMESTAMP "
        "WHERE id IN (%s) AND emailed_at IS NULL" % ",".join("?" * len(ids)),
        ids,
    )
    db.commit()
    return jsonify({"marked": cur.rowcount}), 200


# ---------------------------------------------------------------- handoffs view
# The free-plan handoff path: handoffs are viewed and handled in the
# dashboard here, in the CRM itself. Automatic email delivery is the
# upgrade path (the poller, poll_handoffs.py, on your own computer) —
# the free plan does not email handoffs automatically.

@app.route("/handoffs")
@login_required
def handoffs_view():
    db = get_db()
    rows = db.execute(
        "SELECT id, conversation_id, caller_name, caller_email, "
        "caller_question, summary, transcript_json, handoff_reason, received_at "
        "FROM handoffs WHERE is_handoff = 1 AND emailed_at IS NULL "
        "ORDER BY received_at ASC"
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["transcript"] = _turns_text(
            json.loads(d["transcript_json"]) if d["transcript_json"] else ""
        )
        out.append(d)
    return render_template("handoffs.html", rows=out)


@app.route("/handoffs/<int:handoff_id>/mark-handled", methods=["POST"])
@login_required
def handoff_mark_handled(handoff_id):
    # Reuses the mark-sent logic: "handled" means you have dealt with
    # this handoff, so it leaves the pending list. No schema change.
    db = get_db()
    db.execute(
        "UPDATE handoffs SET emailed_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND emailed_at IS NULL",
        (handoff_id,),
    )
    db.commit()
    return redirect(url_for("handoffs_view"))


# ---------------------------------------------------------------- rotator
# Short-link rotator, in the same app and the same database.
# A code fans out to one or more destinations by weight; every visit is
# a 302 (never 301 — browsers cache 301s, so a swap would not take effect
# for returning visitors), and every click is counted. Admin pages use
# the CRM's own login — one app, one login, no second password.
# Rules ported verbatim from the Cloudflare Worker (piece 6): same slug
# rule, same validation, same error strings, same weighted-pick algorithm.

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-_]{0,63}$")
LINK_NOT_FOUND_HTML = (
    "<!doctype html><html><head><title>Link not found</title></head>"
    "<body style=\"font-family:sans-serif;text-align:center;padding-top:20vh\">"
    "<h1>Link not found</h1><p>This short link does not exist.</p></body></html>"
)


def pick_weighted(destinations):
    total = sum(float(d.get("weight") or 0) for d in destinations)
    if total <= 0:
        return destinations[0]
    roll = random.random() * total
    for d in destinations:
        roll -= float(d.get("weight") or 0)
        if roll <= 0:
            return d
    return destinations[-1]


def valid_destinations(value):
    """Validate a parsed destinations value. Returns an error string or None.
    Same error strings as the Worker."""
    if not value or not isinstance(value, dict):
        return "destinations must be a non-empty list"
    dests = value.get("destinations")
    if not dests or not isinstance(dests, list) or not len(dests):
        return "destinations must be a non-empty list"
    for d in dests:
        if not isinstance(d, dict):
            return "every destination needs an http(s) URL"
        url = d.get("url")
        if not isinstance(url, str) or not re.match(r"^https?://", url):
            return "every destination needs an http(s) URL"
        try:
            w = float(d.get("weight"))
        except (TypeError, ValueError):
            return "every destination needs a weight above 0"
        if w <= 0:
            return "every destination needs a weight above 0"
    return None


def _parse_destinations_form(form):
    """Read the url/weight row pairs off a rotator form. Blank weight = 1.
    Returns (destinations, error)."""
    urls = form.getlist("url")
    weights = form.getlist("weight")
    dests = []
    for i, raw_url in enumerate(urls):
        url = (raw_url or "").strip()
        if not url:
            continue
        raw_w = (weights[i] if i < len(weights) else "").strip()
        if not raw_w:
            weight = 1
        else:
            try:
                weight = float(raw_w)
            except ValueError:
                weight = raw_w  # let valid_destinations reject it
        dests.append({"url": url, "weight": weight})
    err = valid_destinations({"destinations": dests})
    if err:
        return None, err
    # Normalise weights to int when whole, so stored JSON reads clean.
    for d in dests:
        if float(d["weight"]).is_integer():
            d["weight"] = int(d["weight"])
    return dests, None


def _get_link(db, code):
    row = db.execute(
        "SELECT code, destinations FROM links WHERE code = ?", (code,)
    ).fetchone()
    if row is None:
        return None, None
    try:
        value = json.loads(row["destinations"])
    except ValueError:
        return row, None
    return row, value


def _link_clicks(db, code):
    rows = db.execute(
        "SELECT destination, COUNT(*) AS n FROM rotator_clicks "
        "WHERE slug = ? GROUP BY destination ORDER BY n DESC",
        (code,),
    ).fetchall()
    return [{"destination": r["destination"], "n": r["n"]} for r in rows]


@app.route("/r/<code>")
def redirect_code(code):
    code = (code or "").strip().lower()
    if not SLUG_RE.match(code):
        return LINK_NOT_FOUND_HTML, 404
    db = get_db()
    row, value = _get_link(db, code)
    if row is None or value is None:
        return LINK_NOT_FOUND_HTML, 404
    err = valid_destinations(value)
    if err:
        return LINK_NOT_FOUND_HTML, 404
    dest = pick_weighted(value["destinations"])
    try:
        db.execute(
            "INSERT INTO rotator_clicks (slug, destination, ts) VALUES (?, ?, ?)",
            (code, dest["url"], int(time.time())),
        )
        db.commit()
    except Exception:
        # Click logging must never break the redirect.
        pass
    return redirect(dest["url"], code=302)


@app.route("/rotator")
@login_required
def rotator_list():
    db = get_db()
    rows = db.execute(
        "SELECT code, destinations FROM links ORDER BY code"
    ).fetchall()
    links = []
    for r in rows:
        try:
            value = json.loads(r["destinations"])
            dests = value.get("destinations", [])
        except ValueError:
            dests = []
        clicks = _link_clicks(db, r["code"])
        links.append(
            {
                "code": r["code"],
                "destinations": dests,
                "clicks": clicks,
                "total_clicks": sum(c["n"] for c in clicks),
            }
        )
    sample_code = (request.args.get("sample_code") or "").strip()
    sample_url = (request.args.get("sample_url") or "").strip()
    sample_error = (request.args.get("sample_error") or "").strip()
    return render_template(
        "rotator.html",
        links=links,
        error=request.args.get("error"),
        sample_code=sample_code,
        sample_url=sample_url,
        sample_error=sample_error,
    )


@app.route("/rotator/new", methods=["POST"])
@login_required
def rotator_new():
    code = (request.form.get("code") or "").strip().lower()
    if not SLUG_RE.match(code):
        return redirect(
            url_for(
                "rotator_list",
                error="code must be lowercase letters, digits, - or _, max 64 chars",
            )
        )
    dests, err = _parse_destinations_form(request.form)
    if err:
        return redirect(url_for("rotator_list", error=err))
    db = get_db()
    try:
        db.execute(
            "INSERT INTO links (code, destinations) VALUES (?, ?)",
            (code, json.dumps({"destinations": dests})),
        )
        db.commit()
    except sqlite3.IntegrityError:
        return redirect(
            url_for(
                "rotator_list",
                error="A link with that code already exists.",
            )
        )
    return redirect(url_for("rotator_list"))


@app.route("/rotator/<code>/edit", methods=["POST"])
@login_required
def rotator_edit(code):
    code = (code or "").strip().lower()
    db = get_db()
    row, _value = _get_link(db, code)
    if row is None:
        return LINK_NOT_FOUND_HTML, 404
    dests, err = _parse_destinations_form(request.form)
    if err:
        return redirect(url_for("rotator_list", error=err))
    db.execute(
        "UPDATE links SET destinations = ? WHERE code = ?",
        (json.dumps({"destinations": dests}), code),
    )
    db.commit()
    return redirect(url_for("rotator_list"))


@app.route("/rotator/<code>/delete", methods=["POST"])
@login_required
def rotator_delete(code):
    code = (code or "").strip().lower()
    db = get_db()
    # Click rows stay in rotator_clicks as an audit trail.
    db.execute("DELETE FROM links WHERE code = ?", (code,))
    db.commit()
    return redirect(url_for("rotator_list"))


@app.route("/rotator/simulate")
@login_required
def rotator_simulate():
    code = (request.args.get("code") or "").strip().lower()
    db = get_db()
    row, value = _get_link(db, code)
    if row is None or value is None:
        return redirect(
            url_for("rotator_list", sample_error="link not found")
        )
    err = valid_destinations(value)
    if err:
        return redirect(
            url_for("rotator_list", sample_error="stored link is corrupt")
        )
    sample = pick_weighted(value["destinations"])
    return redirect(
        url_for(
            "rotator_list",
            sample_code=code,
            sample_url=sample["url"],
        )
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
