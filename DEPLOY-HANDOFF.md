# Set up the ElevenLabs help-desk email handoff

Deployment is a separate step from the build. All browser work is below
— the code is already built. Do the WSGI edits first, before registering
the webhook.

## What this is

When your ElevenLabs help-desk agent hits its failsafe (can't answer, or
the caller asks for a human), it collects the caller's name, best email,
and question. ElevenLabs does not email transcripts itself — it fires a
`post_call_transcription` webhook. The chain:

```
ElevenLabs webhook
  -> POST /webhooks/elevenlabs on the CRM (PythonAnywhere, verifies the
     HMAC signature, stores one row per conversation in a `handoffs` table)
  -> /handoffs in the CRM dashboard (the free path: you see each handoff
     there and mark it handled)
  -> poll_handoffs.py on your own computer (OPTIONAL: polls pending
     handoffs, emails each one to you via your own Gmail)
```

The server cannot send email itself (no SMTP on the free plan), which is
why the poller lives on your computer. Only failsafe handoffs are ever
emailed or listed: routine answered calls are stored as an audit trail
but never emailed and never appear on /handoffs.

What was built:
- `app.py` — webhook routes, no prompt/KB changes:
  `POST /webhooks/elevenlabs` (HMAC-verified receiver),
  `GET /webhooks/handoffs/pending` (token-protected),
  `POST /webhooks/handoffs/mark-sent` (token-protected),
  `GET /handoffs` + `POST /handoffs/<id>/mark-handled` (the dashboard
  view — "mark handled" reuses the mark-sent logic, no schema change).
- `poll_handoffs.py` — the optional poller (`--dry-run` supported).
- A handoff token you invent — never upload it, never paste it into chat.

## WSGI edits (server file — do FIRST, before registering the webhook)

The server WSGI file is fixed at a path like
`/var/www/<your-username>_pythonanywhere_com_wsgi.py`. Open it from the
Web tab (WSGI configuration file link) and add these lines BEFORE the
`from app import app as application` line (or set them in the Web tab's
"Environment variables" section if your account has one):

```python
os.environ["ELEVENLABS_WEBHOOK_SECRET"] = "<secret from the ElevenLabs dashboard — see step below>"
os.environ["HANDOFF_TOKEN"] = "<a long random value you invent>"
os.environ["HELPDESK_AGENT_ID"] = "<your ElevenLabs help-desk agent's ID>"
```

- The ElevenLabs secret does NOT exist yet. It is created when the
  webhook is registered in the dashboard (next section) and shown once.
  Copy it from the dashboard into the WSGI file — never into chat.
- The token value is one you invent. Keep a copy in a file on your own
  computer (for example `hidden_files/poller_token` next to
  `poll_handoffs.py`) so the poller can read it. Never paste it into
  chat and never upload it.
- The order matters: set all three values and reload BEFORE registering
  the webhook, so the first delivery verifies instead of failing.
  ElevenLabs retries failed deliveries, but 10 consecutive failures can
  auto-disable the webhook.

Then click **Reload** on the Web tab.

## ElevenLabs dashboard steps

1. Sign in to ElevenLabs (Google sign-in first, per the standing rule).
2. **Settings → Webhooks → Create Webhook**.
3. URL: `https://<your-username>.pythonanywhere.com/webhooks/elevenlabs`
4. Subscribe to the **`post_call_transcription`** event ONLY. Do not
   subscribe to `post_call_audio` (audio is not stored or emailed).
5. Copy the generated HMAC secret (shown once at creation) into the
   WSGI file as above, and reload the web app if you have not already.
6. The webhook should show as enabled. If the dashboard offers an
   agent-level webhook on the test agent instead, use the workspace
   Settings → Webhooks path above — it is the documented one.

## Verify each step

1. **CRM still up:** `curl -s -o /dev/null -w "%{http_code}" https://<your-username>.pythonanywhere.com/`
   must return 200 (setup or login page). If it returns 500, check the
   Web tab → Error log — the usual cause is a bad WSGI edit.
2. **Pending endpoint, wrong token (must reject):**
   `curl -s https://<your-username>.pythonanywhere.com/webhooks/handoffs/pending -H "X-Handoff-Token: wrong"`
   must return `{"error":"unauthorized"}` with HTTP 401.
3. **Pending endpoint, right token (must work):** same call with your
   real token must return `{"handoffs":[]}` with HTTP 200.
4. **Live end-to-end test:** drive a real test conversation against
   your help-desk agent that triggers the failsafe — ask a question the
   knowledge base cannot answer, or ask to speak to a human — then give
   a name, a best email, and the question in your own words, and end
   the call. Then:
   a. Open **Handoffs** in the CRM — the call must appear there (one
      row, with the name/email/question from the test call).
   b. Mark it handled — it must leave the list.
5. **Routine-call check (no spam):** run a second test conversation
   where the agent DOES answer from the knowledge base. Nothing must
   appear on /handoffs for it. (It is stored in the `handoffs` table
   with `is_handoff = 0` as an audit row only.)

## Optional: the poller on your own computer

If you want handoffs emailed to you automatically, run
`poll_handoffs.py` on your own computer on a schedule. It only runs
while your computer is on. The free plan does NOT email handoffs
automatically — this is the optional path, not the default.

1. Create a Gmail app password: Google account → Security → 2-step
   verification on → App passwords → create one for "Mail". (A normal
   Gmail password will not work here.)
2. Set the environment variables (same shell that runs the poller):
   - `HANDOFF_SERVER_URL` — your CRM, e.g.
     `https://<your-username>.pythonanywhere.com` (no default — you
     must set it)
   - `HANDOFF_TOKEN_FILE` — path to the file holding your handoff
     token (default: `hidden_files/poller_token` next to the script)
   - `HANDOFF_EMAIL` — the address handoffs go TO and come FROM (yours)
   - `HANDOFF_SMTP_USER` — Gmail address used to log in (default: same
     as HANDOFF_EMAIL)
   - `HANDOFF_SMTP_PASSWORD` — your Gmail app password
3. Test it first with `--dry-run` (prints what would be sent; sends,
   marks, and writes nothing), then with `HANDOFF_FAKE_SEND=1` (writes
   the would-be emails to a local log instead of Gmail).
4. Schedule it: cron on Linux/Mac (for example every 15 minutes),
   Task Scheduler on Windows.

## If a step fails

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Webhook deliveries fail / dashboard shows signature errors | Secret in the WSGI file does not match the dashboard secret, or the reload was missed | Re-copy the secret from the dashboard (create a new webhook if the shown-once secret is lost), reload, check the Error log |
| Webhook returns 503 | `ELEVENLABS_WEBHOOK_SECRET` or `HELPDESK_AGENT_ID` not set in the WSGI file | Add them, reload |
| Pending returns 401 with the real token | Token in the WSGI file does not match the poller's token file | Re-copy from the file on your computer, reload |
| Poller prints "No pending handoffs" after a test call | Webhook never landed (see above) or the call did not trigger the failsafe | Check the dashboard delivery log; make the test call ask for a human explicitly |
| Email does not arrive after the poller says "Sent" | Gmail app password wrong, or 2-step verification off | Check the poller output; re-create the app password. The sent-log (`hidden_files/sent_handoffs.json`) prevents a duplicate if you re-run |
| Webhook shows auto-disabled | 10 consecutive failures | Fix the cause, re-enable it in the dashboard |

## After deploy

- **Do not re-upload `crm.db`.** The server database is the live one.
  The local copy is for builds and tests only.
- The `handoffs` table on the server holds every call from the
  help-desk agent (audit trail). Only `is_handoff = 1` rows are listed
  on /handoffs or emailed.
