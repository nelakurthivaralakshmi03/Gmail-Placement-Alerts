# Placement Alerts: backend (v1)

The API, Gmail monitor and Telegram bot. The website lives separately in `../frontend`.
Run everything from inside this `backend/` folder (the `.env` and `data/` paths are relative to it).
Deploy with the included `Dockerfile` (one instance only). Set `FRONTEND_URL` to the website address.

Monitors a student's Gmail, uses a Groq-hosted LLM to decide whether a new email is a placement/internship
email (exam, assessment, interview, shortlist, offer, deadline), and sends a concise summary to the
student's verified Telegram. Rejections and everything else are ignored. Email content is processed in
memory and discarded; only a hashed duplicate-check marker is stored.

Not in v1: calendar events / day-before reminder, WhatsApp, fake-email warnings, Outlook.

## Setup

1. **Google Cloud**: create an OAuth client (Web application), enable the Gmail API, add redirect URI
   `BASE_URL/auth/callback`, scope `gmail.readonly`. While in "Testing" mode only listed test users can
   connect (100 max). For ~1,200 students the app must go through Google's verification for the
   restricted `gmail.readonly` scope (this includes a security assessment); start the process early.
2. **Telegram**: create a bot with @BotFather; note the token and username.
3. `cp .env.example .env` and fill it in (key-generation commands are in the file).
4. Run:
   ```
   python -m venv .venv && .venv/Scripts/activate   # Windows
   pip install -r requirements.txt
   uvicorn app.main:app --port 8000
   ```
5. Share the bot link/QR. Student taps Start, taps Connect Gmail, taps Allow. No commands to type; pause/resume/delete
   are inline buttons in the chat. Past alerts stay in the Telegram chat history (we never edit or delete them).

Tests: `pytest`

## Flow

`/auth/google` → Gmail read-only consent → refresh token stored encrypted → dashboard →
one-time code deep link `t.me/<bot>?start=<code>` (10 min, single use) verifies the Telegram account →
monitoring starts from that moment (no replay of old mail) → every `POLL_SECONDS` the worker asks Gmail
for new INBOX messages (Promotions/Social/Spam skipped) → Groq LLM classifies/extracts → Telegram message.
If Telegram sending fails the cursor is not advanced, so the email is retried, and the marker prevents duplicates.

## What is stored

`users` (Google email, encrypted refresh token, Telegram chat id, Gmail cursor, on/off),
`link_codes` (temporary), `processed` (user id + SHA-256 of Gmail message id + timestamp, pruned after 60 days).
Never stored: subjects, senders, bodies, extracted details.

Note: the email text is sent to the Groq API for analysis, and the summary is delivered through Telegram,
so tell students that plainly in your privacy notice.

## Pilot notes

- Polling (default 60 s) is the simplest option for ~1,200 users; Gmail push notifications can replace it later
  if latency matters.
- SQLite is fine for the pilot; move to Postgres before scaling beyond a single instance.
- Run a small volunteer pilot first and compare notifications against the inbox to check nothing was missed.
