#!/usr/bin/env python3
"""Import Systeme IO contacts into the CRM database.

Reads the full contact list from the Systeme IO API and inserts each one
with source "systeme.io". Systeme IO does not store a contact name, so
name is left blank for you to fill in. Re-running is safe: existing
emails are skipped.

This script runs on YOUR OWN COMPUTER only — not on PythonAnywhere.
The Systeme IO API is not on PythonAnywhere's free outbound allowlist,
so the server cannot reach it. Run it here, then upload the database
(see DEPLOY.md).

Setup: create a Systeme IO API key in your Systeme IO account
(Settings -> Public API keys) and set it as an environment variable
before running — never paste it into chat, never put it in a file you
upload anywhere:
    SYSTEMEIO_API_KEY=<your key>

Usage:  python import_systemeio.py [--db PATH]
"""
import argparse
import json
import os
import sqlite3
import sys
import urllib.request
import urllib.error
from datetime import date

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
API_BASE = "https://api.systeme.io/api"

TOOLS = (
    "Muse", "Namecheap", "Cloudflare", "Systeme IO", "ElevenLabs",
    "SnapGen", "Blotato", "Udimi", "TPM Rotator", "Synthesia",
)


def api_get(path, query=None):
    key = os.environ.get("SYSTEMEIO_API_KEY") or ""
    if not key:
        print("SYSTEMEIO_API_KEY is not set. Create a Systeme IO API key "
              "in your account (Settings -> Public API keys) and set it.",
              file=sys.stderr)
        raise SystemExit(2)
    url = API_BASE + path
    if query:
        from urllib.parse import urlencode
        url += "?" + urlencode(query)
    req = urllib.request.Request(url, headers={"X-API-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"Systeme IO API error (HTTP {e.code}): "
              f"{e.read().decode('utf-8', 'replace')[:500]}", file=sys.stderr)
        raise SystemExit(1)


def fetch_all():
    contacts = []
    after = None
    while True:
        q = {"limit": 100}
        if after:
            q["startingAfter"] = after
        out = api_get("/contacts", query=q)
        items = out.get("items", [])
        contacts.extend(items)
        if not out.get("hasMore") or not items:
            break
        after = items[-1]["id"]
    return contacts


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--db", default=os.path.join(BASE_DIR, "crm.db"))
    args = p.parse_args()

    contacts = fetch_all()
    print(f"fetched {len(contacts)} contacts from Systeme IO")

    db = sqlite3.connect(args.db)
    db.execute("PRAGMA foreign_keys = ON")
    inserted, skipped = 0, 0
    today = date.today().isoformat()
    for c in contacts:
        email = (c.get("email") or "").strip()
        if not email:
            skipped += 1
            continue
        tags = ",".join(t.get("name", "") for t in c.get("tags", []))
        registered = (c.get("registeredAt") or "")[:10]  # YYYY-MM-DD
        try:
            cur = db.execute(
                "INSERT INTO contacts (name, email, phone, source, date_added, tags, notes, stage) "
                "VALUES ('', ?, '', 'systeme.io', ?, ?, '', 'new')",
                (email, registered or today, tags),
            )
            contact_id = cur.lastrowid
            for tool in TOOLS:
                db.execute(
                    "INSERT OR IGNORE INTO stack (contact_id, tool) VALUES (?, ?)",
                    (contact_id, tool),
                )
            inserted += 1
        except sqlite3.IntegrityError:
            skipped += 1
    db.commit()
    total = db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
    print(f"inserted {inserted}, skipped {skipped} (already present or no email)")
    print(f"total contacts in CRM now: {total}")
    db.close()


if __name__ == "__main__":
    main()
