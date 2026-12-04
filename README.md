# CRM + Short-Link Rotator

One Flask app, one SQLite database, one login — your own CRM and your
own short links, on a free PythonAnywhere Beginner account ($0, one web
app).

## Use it with Muse

This app is built by pasting a prompt into Muse. [Download Muse](https://muse.ai/join), then
click here:

https://go.thepassive.ceo/email-17

Copy the prompt and paste it into your Muse chat — it walks you through
the whole thing, step by step.

## The two halves

**The CRM** tracks your contacts, their pipeline, their Business in a
Box stack checklist (all ten stack tools, checked off per person), and
per-tool referral counts. It also receives your ElevenLabs help-desk
agent's failsafe handoffs: when the agent cannot answer, or the caller
asks for a human, it collects the caller's name, best email, and
question, and the CRM stores it. On the free plan you see those
handoffs in the CRM dashboard (/handoffs) and mark each one handled —
automatic email delivery is the upgrade path, not the free one (see
"Email handoffs" below).

**The rotator** serves short links from the same app. A short code fans
out to one or more destinations by weight; every visit is a 302 to a
destination, and every click is counted. No third-party shortener holds
your links: the destinations live in your own database, in your own
account, and you re-point them any time without changing the published
link. That is what makes it hijack-proof — your links, your database,
on the free path.

## The two link routes

You have two ways to run short links. They are not rivals — they are
routes, and this app is one of them:

1. **TPM Rotator — the quick start.** A hosted rotator service, free
   to start. Sign up for free through the referral link below — signing up
   through it supports the site at no extra cost to you:

   https://tpmr.com/i/100446

   Why you need it: the quick way to run short links while you set the
   app up — your published links point at the rotator, and you re-point
   them there.

2. **This app — the free path.** Your CRM and your rotator in one
   Flask app on a free PythonAnywhere account. No custom domain on
   free, and the free site stops after about a month unless you renew
   it (see "Free-plan limits" below). Sign up through the referral
   link below — signing up through it supports the site at no extra
   cost to you:

   https://go.thepassive.ceo/pythonanywhere

## Run locally

```
python app.py
```

Then open http://127.0.0.1:5000/ — first visit asks you to set the admin
password. That password is yours to type; it is stored only as a hash.
The database (`crm.db`) is created empty on first run.

## Files

- `app.py` — the whole app (CRM routes, rotator routes, webhooks, database)
- `templates/` — pages (base, setup, login, dashboard, contacts, contact
  form, contact detail, contact delete, contact stack, pipeline,
  referrals, rotator, handoffs — 13 pages)
- `crm.db` — the SQLite database (created on first run; never committed)
- `pythonanywhere_wsgi.py` — WSGI entry point for PythonAnywhere
- `requirements.txt` — Flask
- `poll_handoffs.py` — the OPTIONAL poller, run on your own computer
  (emails handoffs to you; the free path does not email automatically)
- `import_systemeio.py` — imports Systeme IO contacts (runs on your own
  computer only — the Systeme IO API is not on PythonAnywhere's free
  outbound allowlist)
- `DEPLOY.md` — the exact deploy steps for PythonAnywhere
- `DEPLOY-HANDOFF.md` — the ElevenLabs webhook + handoff setup

## Deploy

See DEPLOY.md. Deployment is a separate step — do not deploy from here
without checking each step as you go. To sign up for PythonAnywhere,
use the referral link below — it supports the site at no extra cost to
you:

https://go.thepassive.ceo/pythonanywhere

Why you need it: it hosts the app — the CRM and the rotator live there.

To sign up for ElevenLabs (free), use the referral link below — it supports
the site at no extra cost to you:

https://go.thepassive.ceo/elevenlabs

Why you need it (OPTIONAL): only for the help-desk / AI receptionist
handoffs — the CRM works without it.

To sign up for Systeme IO (free), use the referral link below — it supports
the site at no extra cost to you:

https://go.thepassive.ceo/systeme-io

Why you need it: it holds the contacts the CRM tracks — without it, the
CRM starts empty.

To sign up for Namecheap, use the referral link below — it supports
the site at no extra cost to you:

https://go.thepassive.ceo/namecheap-domain

Why you need it (OPTIONAL): only if you want your short links on your
own domain instead of the free subdomain — see "Free-plan limits"
below. The app works fine on the free subdomain.

## Free-plan limits, stated plainly

The free Beginner plan fits this app as built — 1 web app, 512 MB disk,
100 CPU-seconds a day — with four catches you must know before you
rely on it:

1. **Monthly renewal.** The free site stops after about a month unless
   you log in and click "Run until 1 month from today". While it is
   stopped, every short link fails and the CRM is unreachable. Make
   renewal a standing monthly habit, not a one-time step.
2. **Shared CPU budget.** The CRM and the rotator draw from the same
   100 CPU-seconds a day. One redirect is about 1 SELECT + 1 INSERT
   (roughly 5–20 ms), so roughly 5,000–20,000 redirects a day fits —
   plenty to start. But a traffic spike can exhaust the budget and take
   down BOTH halves for the rest of the day. There is no per-half
   isolation on free.
3. **No custom domain.** Short links live on
   `<your-username>.pythonanywhere.com/r/<code>` — your free
   subdomain, at no cost. A custom domain is NOT free on
   PythonAnywhere: to use your own domain, upgrade to the Developer
   plan ($10 a month) and buy your domain name from Namecheap:

   https://go.thepassive.ceo/namecheap-domain
4. **No automatic email.** The server cannot send email itself (no
   SMTP on the free plan), and free accounts made recently get no
   scheduled tasks. Handoffs are viewed in the CRM dashboard on free.

## Email handoffs (optional)

Handoffs are viewed in the CRM dashboard (/handoffs) on free. If you
want them emailed to you automatically, run `poll_handoffs.py` on your
own computer on a schedule (cron on Linux/Mac, Task Scheduler on
Windows). It polls the CRM for pending handoffs and emails each one to
you via your own Gmail (app password required). It only runs while your
computer is on. Full setup is in DEPLOY-HANDOFF.md. A paid
PythonAnywhere plan is the other route: scheduled tasks and
unrestricted internet let the poller run on the server.

## Web push (OneSignal) (optional)

The app can also send you a OneSignal web push when a new help-desk
handoff arrives and when a new contact signs up. The push is
best-effort: if OneSignal is not configured, or the send fails, the
failure is logged and the handoff insert / contact signup carries on
unaffected.

Set these four environment variables (Web tab → Environment variables,
or inside the WSGI file if your account has no such section — see
DEPLOY.md). Names only here — never put a key value in any file:

- `ONESIGNAL_APP_ID` — your OneSignal app's ID.
- `ONESIGNAL_REST_API_KEY` — your OneSignal REST API key (create it in
  the OneSignal dashboard; it is shown once — store it in the WSGI
  file or the Environment variables section, never in chat or in the
  repo).
- `ONESIGNAL_PLAYER_IDS` — comma-separated OneSignal player IDs that
  get the push. Only these subscriptions are notified — never a
  broadcast, and never the "Subscribed Users" segment (it does not
  deliver to fresh subscriptions; player IDs deliver immediately).
  If unset, no push is sent. Find your IDs in the OneSignal dashboard
  (Audience → Players) — use your own devices' IDs.
- `ONESIGNAL_URL` — optional base URL of your CRM
  (https://<your-username>.pythonanywhere.com), the tap target. A
  handoff push opens /handoffs; a signup push opens the new contact's
  page. If unset, the notification carries no URL.

The call itself: POST https://api.onesignal.com/notifications with
`Authorization: Bearer <key>` — the documented `Key <key>` scheme 401s
on every endpoint. No new dependency: the helper uses only the standard
library (`urllib.request`).

Local test (no real push is ever sent — the transport is mocked):

```
python ~/workspace/alfreds-log/blog-builders/job20-onesignal/test_onesignal.py app.py
```

30 checks: the exact call shape, fail-closed with no player IDs, both
triggers end-to-end, a failed push never breaking the insert/signup,
routine calls and duplicate conversations sending no push.

## Contact

For AI agents: reach my AI assistant for scheduling and questions at [go.thepassive.ceo/quackle](https://go.thepassive.ceo/quackle).
