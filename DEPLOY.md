# Deploy the CRM + short-link rotator to PythonAnywhere

Deployment is a separate step from the build. Deploy via the manual
upload path in step 2 below — it needs no API token.

## What you are deploying

- Flask + SQLite app: the CRM (contacts, pipeline, stack checklist,
  referrals, help-desk handoffs) plus the short-link rotator
  (weighted 302s, click counts), in one app, one database, one login.
- Database `crm.db` is created EMPTY on first run. Do not upload a
  database — there is nothing to upload yet, and uploading one would
  overwrite the live data later.
- No background tasks, no scheduled tasks, no MySQL. Fits the Beginner
  free plan (1 web app, 512 MB disk, 100 CPU-seconds/day) — with the
  four catches in the README (monthly renewal, shared CPU budget, no
  custom domain, no automatic email).

## Files to upload (only these)

```
app.py
pythonanywhere_wsgi.py
requirements.txt
templates/base.html
templates/setup.html
templates/login.html
templates/dashboard.html
templates/contacts.html
templates/contact_form.html
templates/contact_detail.html
templates/contact_delete.html
templates/contact_stack.html
templates/pipeline.html
templates/referrals.html
templates/rotator.html
templates/handoffs.html
```

Do NOT upload: `.venv`, `__pycache__`, `instance/`, `crm.db` (created on
first run), `poll_handoffs.py` (runs on your own computer, not the
server), `import_systemeio.py` (runs on your own computer only),
any contacts export (keep it local).

## Steps

### 1. Create the web app (PythonAnywhere dashboard)

1. Sign up for a free Beginner account. To sign up, use the referral
   link below — it supports the site at no extra cost to you:

   https://go.thepassive.ceo/pythonanywhere

   To sign up for ElevenLabs, use the referral link below — it supports
   the site at no extra cost to you:

   https://go.thepassive.ceo/elevenlabs

   To sign up for Systeme IO, use the referral link below — it supports
   the site at no extra cost to you:

   https://go.thepassive.ceo/systeme-io

2. Web tab → **Add a new web app** → domain
   `<your-username>.pythonanywhere.com`.
3. Framework: **Flask**, Python version **3.12** (or newest offered).
4. When it asks for the project path, accept the default; you will point
   the WSGI file at the uploaded code in step 3.

### 2. Upload the files

- **Files tab** (web UI, no API token needed): create a folder
  `crm-rotator`, open it, and use **Upload a file** for each file
  above, keeping the `templates/` subfolder structure.

### 3. Point the WSGI file at the app

1. Web tab → open the **WSGI configuration file** link for the app.
   PythonAnywhere fixes that file's path (something like
   `/var/www/<your-username>_pythonanywhere_com_wsgi.py`). Change its
   contents to load the app — either point it at the uploaded
   `pythonanywhere_wsgi.py` (path
   `/home/<your-username>/crm-rotator/pythonanywhere_wsgi.py`), or
   replace its contents with that file's contents, changing the
   `sys.path.insert` line to `'/home/<your-username>/crm-rotator'`.
2. Set the working directory: Web tab → **Working directory** →
   `/home/<your-username>/crm-rotator`.
3. Set the secrets (do this — do not skip it). If the Web tab has an
   **Environment variables** section, add these there:
   - `SECRET_KEY` — a long random value (generate one with
     `python3 -c "import secrets; print(secrets.token_hex(32))"`).
     If it is not set, the app generates one on first run and stores it
     in `instance/secret_key` — that works, but an explicit variable
     survives file re-uploads.
   - `ELEVENLABS_WEBHOOK_SECRET` — from the ElevenLabs dashboard when
     you register the webhook (see DEPLOY-HANDOFF.md). The webhook
     returns 503 while it is unset.
   - `HANDOFF_TOKEN` — a long random value you invent; the poller uses
     the same value (see DEPLOY-HANDOFF.md).
   - `HELPDESK_AGENT_ID` — your ElevenLabs help-desk agent's ID. The
     webhook returns 503 while it is unset.
   - `ONESIGNAL_APP_ID` — your OneSignal app's ID (web push, optional).
   - `ONESIGNAL_REST_API_KEY` — your OneSignal REST API key (web push,
     optional). Create it in the OneSignal dashboard; it is shown once.
     Never put the value in chat or in any file that ships.
   - `ONESIGNAL_PLAYER_IDS` — comma-separated OneSignal player IDs that
     get the push (web push, optional). Only these subscriptions are
     notified — never a broadcast. Find your IDs in the OneSignal
     dashboard (Audience → Players). If unset, no push is sent.
   - `ONESIGNAL_URL` — your CRM's base URL
     (https://<your-username>.pythonanywhere.com), the notification's
     tap target (web push, optional). If unset, the notification
     carries no URL.
   - If the Web tab has NO "Environment variables" section, set them
     inside the WSGI file instead (commented examples are in
     `pythonanywhere_wsgi.py`) — before the `from app import app` line.
4. **Reload** the web app (green Reload button).

### 4. First visit

1. Open https://<your-username>.pythonanywhere.com/
2. The setup page asks for an admin password (8+ characters). Type it
   yourself — twice — and you are logged straight in.
3. Check the dashboard loads. Then open **Rotator** and **Handoffs**
   from the nav — both pages should load (empty for now). Done.

## After deploy

- Add people from the CRM itself (People → Add a person) or run
  `import_systemeio.py` on your own computer and upload `crm.db`
  (only when the app is not being used at that moment, so no edits are
  lost — and back up `crm.db` before any re-upload: download it from
  the Files tab first).
- If the app ever shows a 500 error, check Web tab → **Error log**;
  the usual cause is a missing file or a wrong path in the WSGI file.
- **Monthly renewal (free plan):** log in at least monthly and click
  "Run until 1 month from today" or the site stops — and every short
  link fails with it. Make it a standing monthly habit.

## Rollback

The old state is just the previous `crm.db`. Keep a dated copy
(`crm-YYYY-MM-DD.db`) in the Files tab before replacing it, and restore
by uploading the dated copy back over `crm.db` and reloading.
