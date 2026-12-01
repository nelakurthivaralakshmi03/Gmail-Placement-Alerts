# Placement Alerts: Production Plan

Status date: 2026-11-26. Based on a read of every file in `app/`, `tests/`, `scripts/`, README and docs.
Current state: works locally for one user (you). 16 tests. Not hosted, no privacy policy, SQLite, no monitoring.

---

## 1. Verdict

| Target | Ready? | What gates it |
|---|---|---|
| Pilot, 20-90 volunteers (Google "unverified", In production) | ~2-3 weeks of work | Phase 0-2 below |
| All ~1,200 students | **No** | Google restricted-scope verification (CASA security assessment), Postgres, paid LLM tier, Phase 3 |

The biggest non-code blocker is Google. `gmail.readonly` is a *restricted* scope. Past ~100 users you need OAuth verification + an annual third-party security assessment (paid). Cheaper alternative: if your college uses Google Workspace, ask the admin to register the app as **Internal** (no verification, students sign in with college accounts only; it would not cover personal Gmail).

---

## 2. Findings from the code review

### Must fix before ANY public launch (P0)

| # | Where | Issue | Fix |
|---|---|---|---|
| 1 | `config.py` `SECRET_KEY` default `"dev-only-change-me"` | App starts silently with a known session-signing key if the env var is missing; anyone could forge a session cookie and read/delete any account. | Refuse to start when `BASE_URL` is https and the key is the default or short. |
| 2 | `main.py` `/connect` + `/auth/callback` | **Account-binding phishing.** An attacker opens the bot, gets a connect link, sends it to a victim. Victim clicks Continue -> Google consent -> the victim's email summaries go to the attacker's Telegram. The warning text is the only defence. | A confirmation sent to the Telegram chat doesn't help, because the attacker owns that chat. Mitigations: (a) warn loudly on the page, showing the Telegram name that will receive mail, (b) restrict sign-in to your college domain with `ALLOWED_EMAIL_DOMAINS`, (c) show a short code on the web page after Google sign-in that the student must type into the bot. Only (c) proves the same person holds both accounts, so it's the real fix. |
| 3 | `main.py` `/delete`, `db.delete_user` | Deleting an account does not revoke the Google refresh token. User believes access ended, but the token stays valid. | Call `https://oauth2.googleapis.com/revoke` with the decrypted token before deleting (web and Telegram paths). |
| 4 | `main.py` POST routes | No CSRF tokens. SameSite=lax protects most cases, but production should not rely on one header. | Add a per-session CSRF token to the three POST forms, or enforce `Origin` check. |
| 5 | `worker.py` `process_user` | **Poison email blocks the whole inbox.** If classify or send raises for one message (Groq 400, 429 loop, Telegram 400), the cursor never advances, so that student gets nothing, forever, retried every minute. | Per-message try/except with a retry counter in `processed`-style table; after N failures send a "could not analyse, check inbox" alert and move on. Exponential backoff on 429/5xx. |
| 6 | `gmail.py` `new_message_ids` 404 path | Stale history cursor silently skips every email since. Student misses mail without knowing, which your own prompt calls "the worst outcome". | Telegram-notify the student "monitoring gap, check inbox from <date>" and log a metric. |
| 7 | `main.py` `lifespan` | Worker and Telegram long-poll run as threads inside the web process. Two replicas or `--workers 2` = duplicate alerts and Telegram 409 conflicts. | Run exactly 1 instance for the pilot (documented), then split into `web` and `worker` processes, with Telegram switched to a webhook. |
| 8 | No privacy policy / terms / consent page | Required by Google verification and by law (India DPDP Act 2023 if students are in India: notice, consent, withdrawal, grievance contact). Email text goes to Groq and summaries to Telegram. | Publish `/privacy` and `/terms`; link on home page and OAuth consent screen. Template in section 5. |
| 9 | `.env` holds live secrets in a folder with no git | Fine locally. Risk is accidental share (zip, cloud sync, screen share). | Rotate all 5 secrets when moving to the server; use host secret manager, never ship `.env`. |

### Should fix for the pilot (P1)

| # | Where | Issue | Fix |
|---|---|---|---|
| 10 | `classifier.py` | No retry/backoff, 60s timeout, free-tier Groq rate limits will hit during placement drives. | Retry with jitter on 429/5xx, honour `Retry-After`, fallback model, paid tier. Check Groq's data-retention terms since student email text is sent there. |
| 11 | `telegram.py` `send` | No handling of 429 `retry_after`. | Sleep and retry once. |
| 12 | Whole app | No `/healthz`, no metrics, no alerting. | Add `/healthz` (DB ping + worker heartbeat age). Uptime monitor + error tracker (Sentry). |
| 13 | `db.py` | Opens a new SQLite connection per call under one global lock; 8 worker threads serialise on it. | OK for pilot. Move to Postgres + pool before scaling. Use Alembic migrations (schema is `CREATE IF NOT EXISTS` only; no migration path). |
| 14 | `requirements.txt` | All `>=`, no lock file. Builds are not reproducible. | Pin with `pip-compile` or `uv lock`. |
| 15 | `crypto.py` | Single Fernet key, no rotation. | Use `MultiFernet([new, old])`. |
| 16 | `main.py` | No rate limiting on `/connect`, `/auth/*`; no security headers. | Reverse proxy limits; add HSTS, `X-Content-Type-Options`, CSP, `Referrer-Policy`. |
| 17 | `main.py` | `OAUTHLIB_RELAX_TOKEN_SCOPE` set globally; insecure-transport flag keyed off BASE_URL string. | Keep relax flag only if needed; assert `https://` in production mode. |
| 18 | Prompt injection | Email text is untrusted; an attacker email can make the bot relay a phishing link as a "placement alert". Prompt says ignore instructions, which helps but isn't a guarantee. | Show sender domain prominently (already shown), flag links whose domain differs from sender domain, keep `needs_check` warning. |
| 19 | Tests | Cover db/format/classifier. Nothing covers `worker`, HTTP routes, `new_message_ids`, OAuth callback. | Add route tests with `TestClient`, worker tests with fake Gmail/Telegram. Add CI. |
| 20 | `main.py` `monitoring` route | `upsert_user` sets `monitoring=1` on every re-login, undoing a deliberate pause. | Preserve the existing value unless the pause was due to revoked access. |

### Later (P2)
Gmail push (Pub/Sub) instead of polling, calendar reminders, WhatsApp/Outlook, log retention policy, admin dashboard, data export.

---

## 3. Plan of action

### Phase 0: Decisions (days 1-3)
- [ ] Pick scope: pilot (<=90) vs all 1,200. Decide Internal (Workspace) vs verified public app.
- [ ] Name the legal owner / data controller and a grievance contact email.
- [ ] Choose host: one small VM or container platform (Railway / Fly / Render / AWS Lightsail). Needs persistent disk (SQLite) or managed Postgres.
- [ ] Domain name + HTTPS.

### Phase 1: Code hardening (week 1)
- [ ] Items 1, 3, 4, 5, 6, 7, 20 from the table.
- [ ] Item 2: typed confirmation code between web page and bot.
- [ ] Add `MAX_USERS` cap + waiting-list message (already on your status page).
- [ ] `/healthz`, structured JSON logging, Sentry.
- [ ] Pin dependencies, add CI (pytest on push), expand tests.

### Phase 2: Deploy + pilot (weeks 2-3)
- [ ] Dockerfile, deploy single instance, secrets in host manager, rotate all keys.
- [ ] Set `BASE_URL`, add redirect URI in Google Cloud, set app to "In production".
- [ ] Publish `/privacy`, `/terms`; add to OAuth consent screen.
- [ ] Nightly backup of DB (encrypted) and a tested restore.
- [ ] Pilot with 20-90 volunteers for one placement cycle. Track missed alerts vs false alarms (template in section 5).

### Phase 3: Scale to all students (after pilot)
- [ ] Submit Google OAuth verification (privacy policy, demo video, scope justification) and CASA assessment; budget 4-8 weeks.
- [ ] Postgres + Alembic; split web and worker; Telegram webhook.
- [ ] Paid LLM tier with DPA; queue for LLM calls with rate limiting.
- [ ] Load test: 1,200 users x 60 s polls, plus a 500-email burst.
- [ ] Runbook, on-call owner, status messaging to students.

---

## 4. Go / No-go checklist (copy into a tracker)

```
GATE                                              OWNER     DONE  DATE
Secrets rotated, none in repo/zip                 ______    [ ]   ____
SECRET_KEY + TOKEN_ENCRYPTION_KEY set (prod)      ______    [ ]   ____
HTTPS live, BASE_URL matches Google redirect URI  ______    [ ]   ____
Privacy policy + terms published and linked       ______    [ ]   ____
Delete revokes Google token (tested)              ______    [ ]   ____
Poison-email handling tested                      ______    [ ]   ____
Single instance enforced / documented             ______    [ ]   ____
Backups + restore tested                          ______    [ ]   ____
Health check + uptime alert + error tracker       ______    [ ]   ____
MAX_USERS cap in place                            ______    [ ]   ____
LLM provider terms reviewed (retention/training)  ______    [ ]   ____
Pilot: >= 2 weeks, 0 missed critical emails       ______    [ ]   ____
```

---

## 5. Sample formats

### 5.1 Production `.env` (values come from the host's secret manager)

```
APP_ENV=production
BASE_URL=https://alerts.yourcollege.edu
SECRET_KEY=<32+ random bytes>            # app must refuse to start if missing
TOKEN_ENCRYPTION_KEYS=<new_key>,<old_key> # newest first (MultiFernet)
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
TELEGRAM_BOT_TOKEN=
TELEGRAM_BOT_USERNAME=
TELEGRAM_WEBHOOK_SECRET=<random>         # once on webhook
GROQ_API_KEY=
GROQ_MODEL=
GROQ_FALLBACK_MODEL=
DATABASE_URL=postgresql://user:pass@host:5432/alerts
MAX_USERS=90
ALLOWED_EMAIL_DOMAINS=                   # optional, e.g. yourcollege.edu
POLL_SECONDS=60
SENTRY_DSN=
```

### 5.2 Dockerfile

```dockerfile
FROM python:3.11-slim
WORKDIR /srv
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY app ./app
ENV PYTHONUNBUFFERED=1
# ONE worker: the monitor thread runs inside this process (see finding 7)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
```

### 5.3 Privacy policy skeleton

```
Placement Alerts: Privacy Policy                    Effective: <date>
1. Who we are: <legal owner>, contact/grievance: <email>
2. What we access: new emails in your Gmail inbox, read-only (gmail.readonly).
3. What we do: an AI model (provided by <Groq>) reads each new email's text to decide if it
   is a placement/internship email. If yes, a summary incl. sender and subject is sent to
   your Telegram. Telegram stores it under its own policy.
4. What we store: your Google email, an encrypted access token, your Telegram chat ID,
   a hashed duplicate marker per email (60 days). We do NOT store email content.
5. Who receives data: Google (OAuth), <Groq> (email text, processing only), Telegram (alerts), <host>.
6. Your choices: pause / delete in the bot or website; deletion removes our records and
   revokes our Google access. You can also revoke at myaccount.google.com/permissions.
7. Security: tokens encrypted at rest, HTTPS only, access limited to <named roles>.
8. Retention: markers 60 days; account data until you delete it.
9. Google API Services User Data Policy: our use of information received from Google APIs
   adheres to the Google API Services User Data Policy, including the Limited Use requirements.
10. Changes and contact: <email>
```

### 5.4 Incident runbook entry

```
INCIDENT: <title>              Severity: SEV1/2/3        Opened: <time>   Owner: <name>
Symptom:            (what students see)
Detection:          (alert / student report)
Impact:             (# students, emails delayed/missed/duplicated)
Immediate action:   (pause worker? rotate key? revoke tokens?)
Root cause:
Student comms sent: [ ] Telegram broadcast  [ ] Website banner
Follow-ups:         (ticket links, owner, due date)
If personal data exposed: notify <grievance owner> within <policy window>.
```

### 5.5 Pilot evaluation sheet (one row per placement email in the inbox)

```
Date | Student (anonymous ID) | Real placement email? (Y/N) | Alert received? (Y/N) | Delay (min) | Details correct? (Y/N/part) | Notes
```
Targets before scaling: recall >= 99% on real placement emails, false alarms < 5%, median delay < 3 min, zero duplicate alerts.

### 5.6 Weekly ops report

```
Week of: ____   Active users: ___   New: ___   Deleted: ___   Revoked: ___
Emails scanned: ___   Alerts sent: ___   LLM errors: ___   Telegram errors: ___
Missed-email reports: ___   Duplicates: ___   p95 alert delay: ___ min
Open incidents: ___   Next-week actions: ___
```
