#!/usr/bin/env python3
"""Poll your CRM for unsent ElevenLabs help-desk handoffs and email each
one to your own address via Gmail.

Chain: ElevenLabs post_call_transcription webhook -> Flask receiver on
PythonAnywhere (stores handoffs in the CRM database) -> this poller on
YOUR OWN COMPUTER -> Gmail to your address. The server cannot send email
itself (no SMTP on the free plan), so the poller lives here, not on the
server.

This is the OPTIONAL path. On the free plan, handoffs are viewed and
handled in the CRM dashboard (/handoffs) — that works with no poller at
all. The poller only adds automatic email delivery, and it only runs
while your computer is on. The free plan does NOT email handoffs
automatically.

Setup:
    1. Create a Gmail app password: Google account -> Security ->
       2-step verification on -> App passwords -> create one for "Mail".
       (A normal Gmail password will not work here.)
    2. Set the environment variables below (or put them in the same
       shell that runs the poller — never in chat, never in a file you
       upload anywhere):
           HANDOFF_SERVER_URL   your CRM, e.g. https://yourname.pythonanywhere.com
           HANDOFF_TOKEN_FILE   path to the file holding your handoff token
                                (default: hidden_files/poller_token next to
                                this script — the same value you put in the
                                WSGI file as HANDOFF_TOKEN)
           HANDOFF_EMAIL        the address handoffs go TO and come FROM
           HANDOFF_SMTP_USER    Gmail address used to log in (default: same
                                as HANDOFF_EMAIL)
           HANDOFF_SMTP_PASSWORD your Gmail app password
    3. Run it on a schedule: cron on Linux/Mac (e.g. every 15 minutes),
       Task Scheduler on Windows. It only runs when invoked, and only
       while your computer is on.

Usage:
    python poll_handoffs.py [--dry-run]

--dry-run prints what would be sent without sending, marking, or
writing the sent-log.

Safety: the sent-log (sent_handoffs.json) records every conversation_id
already emailed. A row whose email was sent but whose mark-sent failed
is NOT emailed again on the next run — the poller just re-marks it sent.
Nothing is ever invented: the email carries only what the handoff row
holds, with "(not captured)" for blanks.

Test seam: HANDOFF_FAKE_SEND=1 writes the would-be emails to
HANDOFF_FAKE_LOG (default /tmp/handoff_fake_sends.log) instead of
calling Gmail. Test-only; never set it in production.
"""
import argparse
import json
import os
import smtplib
import sys
import urllib.request
import urllib.error
from email.message import EmailMessage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HIDDEN_DIR = os.path.join(BASE_DIR, "hidden_files")

SERVER_URL = os.environ.get("HANDOFF_SERVER_URL") or ""
TOKEN_FILE = os.environ.get(
    "HANDOFF_TOKEN_FILE", os.path.join(HIDDEN_DIR, "poller_token")
)
SENT_LOG = os.environ.get(
    "HANDOFF_SENT_LOG", os.path.join(HIDDEN_DIR, "sent_handoffs.json")
)
TO = os.environ.get("HANDOFF_EMAIL") or ""
FROM = TO
SMTP_USER = os.environ.get("HANDOFF_SMTP_USER") or TO
SMTP_PASSWORD = os.environ.get("HANDOFF_SMTP_PASSWORD") or ""

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465


def read_token():
    with open(TOKEN_FILE, "r") as f:
        return f.read().strip()


def api_get_pending(token):
    req = urllib.request.Request(
        SERVER_URL + "/webhooks/handoffs/pending",
        headers={"X-Handoff-Token": token},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))["handoffs"]


def api_mark_sent(token, ids):
    body = json.dumps({"ids": ids}).encode("utf-8")
    req = urllib.request.Request(
        SERVER_URL + "/webhooks/handoffs/mark-sent",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Handoff-Token": token,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_sent_log():
    try:
        with open(SENT_LOG, "r") as f:
            data = json.load(f)
        return set(data) if isinstance(data, list) else set()
    except (FileNotFoundError, ValueError):
        return set()


def save_sent_log(sent):
    os.makedirs(os.path.dirname(SENT_LOG), exist_ok=True)
    tmp = SENT_LOG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(sorted(sent), f, indent=2)
    os.replace(tmp, SENT_LOG)


def render_transcript(transcript):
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


def build_email(h):
    name = (h.get("caller_name") or "").strip()
    email = (h.get("caller_email") or "").strip()
    question = (h.get("caller_question") or "").strip()
    summary = (h.get("summary") or "").strip()
    transcript = render_transcript(h.get("transcript")).strip()
    if name and question:
        subject = f"Help desk handoff: {name} — {question[:60]}"
    elif name:
        subject = f"Help desk handoff: {name}"
    else:
        subject = "Help desk handoff: (caller unknown)"
    body = (
        "Help desk handoff — the agent could not answer, or the caller asked\n"
        "for a human, so it collected a follow-up.\n"
        "\n"
        f"Name: {name or '(not captured)'}\n"
        f"Best email: {email or '(not captured)'}\n"
        f"Question: {question or '(not captured)'}\n"
        f"Call summary: {summary or '(none)'}\n"
        f"Conversation: {h.get('conversation_id') or '(unknown)'}\n"
        f"Received: {h.get('received_at') or '(unknown)'}\n"
        "\n"
        "Transcript:\n"
        f"{transcript or '(no transcript stored)'}\n"
    )
    return subject, body


def send_email(subject, body):
    if os.environ.get("HANDOFF_FAKE_SEND") == "1":
        fake_log = os.environ.get(
            "HANDOFF_FAKE_LOG", "/tmp/handoff_fake_sends.log"
        )
        with open(fake_log, "a") as f:
            f.write(f"SUBJECT: {subject}\n{body}\n---\n")
        return True
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = FROM
    msg["To"] = TO
    msg.set_content(body)
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=60) as smtp:
            smtp.login(SMTP_USER, SMTP_PASSWORD)
            smtp.send_message(msg)
    except Exception as e:
        print(f"Gmail send failed: {e}", file=sys.stderr)
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="print what would be sent; send/mark nothing")
    args = parser.parse_args()

    if not SERVER_URL:
        print("HANDOFF_SERVER_URL is not set. Set it to your CRM's address, "
              "e.g. https://yourname.pythonanywhere.com", file=sys.stderr)
        return 2
    if not TO or not SMTP_PASSWORD:
        print("HANDOFF_EMAIL and HANDOFF_SMTP_PASSWORD are not set. "
              "Set them to your own address and your Gmail app password.",
              file=sys.stderr)
        return 2

    token = read_token()
    pending = api_get_pending(token)
    if not pending:
        print("No pending handoffs.")
        return 0

    sent = load_sent_log()
    to_send = []
    to_remark = []
    for h in pending:
        cid = h.get("conversation_id") or ""
        if cid and cid in sent:
            # Already emailed once; the earlier mark-sent must have failed.
            # Do not re-send — just re-mark it below.
            to_remark.append(h["id"])
        else:
            to_send.append(h)

    if args.dry_run:
        for h in to_send:
            subject, body = build_email(h)
            print(f"=== would send (id {h['id']}, {h.get('conversation_id')}) ===")
            print(f"Subject: {subject}")
            print(body)
        if to_remark:
            print(f"Would re-mark {len(to_remark)} already-emailed row(s) as sent.")
        print(f"Dry run: {len(to_send)} to send, {len(to_remark)} to re-mark, "
              "nothing sent or marked.")
        return 0

    newly_sent_ids = []
    for h in to_send:
        subject, body = build_email(h)
        if not send_email(subject, body):
            print(f"FAILED to send handoff id {h['id']} "
                  f"({h.get('conversation_id')}); stopping.", file=sys.stderr)
            return 1
        cid = h.get("conversation_id") or ""
        if cid:
            sent.add(cid)
        newly_sent_ids.append(h["id"])
        print(f"Sent handoff id {h['id']} ({cid})")

    save_sent_log(sent)

    mark_ids = newly_sent_ids + to_remark
    if mark_ids:
        try:
            result = api_mark_sent(token, mark_ids)
            print(f"Marked sent on server: {result.get('marked')} row(s).")
        except urllib.error.HTTPError as e:
            print(f"WARNING: mark-sent failed (HTTP {e.code}). The sent-log "
                  "prevents duplicate emails; the next run will re-mark.",
                  file=sys.stderr)
            return 1
        except Exception as e:
            print(f"WARNING: mark-sent failed ({e}). The sent-log prevents "
                  "duplicate emails; the next run will re-mark.", file=sys.stderr)
            return 1

    print(f"Done: {len(newly_sent_ids)} emailed, {len(to_remark)} re-marked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
