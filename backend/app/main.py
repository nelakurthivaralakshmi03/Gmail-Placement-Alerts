import logging
import re
import os
import threading
import time
import traceback
from contextlib import asynccontextmanager
from html import escape

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import config, crypto, db, gmail, telegram, worker

logging.basicConfig(level=logging.INFO)
class _RedactSecrets(logging.Filter):
    """Telegram puts the bot token in request URLs, which end up in log lines and tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        secrets_ = [s for s in (config.TELEGRAM_BOT_TOKEN, config.GROQ_API_KEY, config.GOOGLE_CLIENT_SECRET) if s]
        if not secrets_:
            return True
        text = record.getMessage()
        if record.exc_info:
            text += "\n" + "".join(traceback.format_exception(*record.exc_info))
            record.exc_info = None
        for s in secrets_:
            text = text.replace(s, "***")
        record.msg, record.args, record.exc_text = text, (), None
        return True


for _h in logging.getLogger().handlers:
    _h.addFilter(_RedactSecrets())
# httpx logs full request URLs, which for Telegram contain the bot token. Keep it out of logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

if config.BASE_URL.startswith("http://localhost") or config.BASE_URL.startswith("http://127."):
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")  # local development only
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    threading.Thread(target=worker.run_forever, daemon=True, name="gmail-monitor").start()
    threading.Thread(target=telegram.poll_forever, daemon=True, name="telegram-bot").start()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=config.SECRET_KEY,
    same_site="lax",
    https_only=config.BASE_URL.startswith("https://"),
)

if config.FRONTEND_ORIGINS:
    # The website lives on another domain and only needs to read public, non-sensitive status.
    app.add_middleware(CORSMiddleware, allow_origins=config.FRONTEND_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Placement Alerts</title>
<style>
body{{margin:0;min-height:100vh;font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#eef1fb;line-height:1.6;
background:radial-gradient(900px 500px at 85% -10%,#1d2260 0%,transparent 60%),radial-gradient(700px 500px at -10% 30%,#0f3a3a 0%,transparent 55%),#080b16}}
main{{max-width:560px;margin:0 auto;padding:56px 18px}}
h1{{font-family:"Iowan Old Style",Palatino,Georgia,serif;font-weight:500;font-size:38px;line-height:1.1;margin:0 0 14px}}
h3{{margin:0 0 8px}}
a{{color:#5cf2c5}}
.btn{{display:inline-block;padding:12px 20px;border-radius:999px;background:linear-gradient(135deg,#5cf2c5,#7ef6d6);color:#04130e;font-weight:650;text-decoration:none;border:0;font-size:15px;cursor:pointer}}
.btn.grey{{background:rgba(255,255,255,.1);color:#eef1fb}}.btn.red{{background:#ff7a59;color:#2a0b03}}
.box{{border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.045);border-radius:18px;padding:18px 20px;margin:16px 0}}
small{{color:#9aa3c0}}form{{display:inline-block;margin:2px 6px 2px 0}}
</style></head><body><main>{body}</main></body></html>"""


def page(body: str) -> HTMLResponse:
    return HTMLResponse(PAGE.format(body=body))


FULL_PAGE = ("<h1>Pilot is full</h1><p>Thanks for your interest. All pilot places are taken right now. "
             "Please try again later.</p>")


def _same_origin(request: Request) -> None:
    """CSRF guard for POST routes: a browser always sends Origin (or Referer) on a cross-site POST."""
    seen = request.headers.get("origin") or request.headers.get("referer")
    if seen and not (seen == config.BASE_URL or seen.startswith(config.BASE_URL + "/")):
        raise HTTPException(status_code=403, detail="Cross-site request blocked")


class SignupIn(BaseModel):
    name: str
    phone: str
    college: str = ""
    consent: bool = False


_signup_hits: dict[str, list[float]] = {}


def _rate_limited(key: str, limit: int = 10, window: int = 3600) -> bool:
    now = time.time()
    hits = [t for t in _signup_hits.get(key, []) if now - t < window]
    limited = len(hits) >= limit
    if not limited:
        hits.append(now)
    _signup_hits[key] = hits
    return limited


def normalize_phone(raw: str) -> str | None:
    """'+91 98765-43210' -> '+919876543210'. None if it does not look like a phone number."""
    digits = re.sub(r"\D", "", raw)
    if not 8 <= len(digits) <= 15:
        return None
    return "+" + digits


@app.post("/api/signup")
def signup(body: SignupIn, request: Request):
    """Website sign-up: stores name + mobile number (+ optional college), returns the Telegram deep link."""
    if _rate_limited(request.client.host if request.client else "?"):
        return JSONResponse({"ok": False, "error": "Too many attempts. Please try again later."}, status_code=429)
    name = " ".join(body.name.split())
    phone = normalize_phone(body.phone)
    if not 2 <= len(name) <= 80:
        return JSONResponse({"ok": False, "error": "Please enter your full name."}, status_code=422)
    if not phone:
        return JSONResponse({"ok": False, "error": "Please enter a valid mobile number."}, status_code=422)
    if not body.consent:
        return JSONResponse({"ok": False, "error": "Please tick the consent box to continue."}, status_code=422)
    full = db.is_full()
    token = db.create_signup(name, phone, " ".join(body.college.split())[:120], waitlisted=full)
    if full:
        return {"ok": True, "waitlisted": True, "name": name}
    return {"ok": True, "waitlisted": False, "name": name,
            "bot_link": f"https://t.me/{config.TELEGRAM_BOT_USERNAME}?start=su_{token}"}


@app.get("/api/status")
def status():
    """Public numbers for the website: how many pilot places are left. No personal data."""
    used, cap = db.count_users(), config.MAX_USERS
    return {"open": not db.is_full(), "used": used, "capacity": cap,
            "spots_left": max(cap - used, 0) if cap else None, "bot": config.TELEGRAM_BOT_USERNAME}


@app.get("/healthz")
def healthz():
    """Uptime check: database reachable, and the monitor loop has finished a cycle recently."""
    try:
        db.count_users()
    except Exception:
        return JSONResponse({"ok": False, "reason": "database"}, status_code=503)
    age = time.time() - worker.last_cycle_at if worker.last_cycle_at else None
    stalled = age is not None and age > max(300, config.POLL_SECONDS * 5)
    return JSONResponse({"ok": not stalled, "monitor_seconds_since_cycle": None if age is None else int(age)},
                        status_code=503 if stalled else 200)


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    if config.FRONTEND_URL:
        return RedirectResponse(config.FRONTEND_URL)
    if request.session.get("uid") and db.get_user(request.session["uid"]):
        return RedirectResponse("/dashboard")
    return page(
        """<h1>Placement Alerts</h1>
<p>Get a Telegram message when an exam, interview, shortlist, offer or deadline email reaches your inbox.</p>
<div class="box"><b>What we do with your email</b><br>
We read new emails only to decide whether they are placement or internship emails, send you a short summary,
and then discard the content. We never keep your emails. We only keep an account record and a hidden
duplicate-check marker per email. Access is read-only, and you can delete everything at any time.</div>
<a class="btn" href="https://t.me/%s">Start in Telegram</a>
<p><small>Open the bot, press Start, tap Connect Gmail. That's all.</small></p>""" % config.TELEGRAM_BOT_USERNAME
    )


@app.get("/connect", response_class=HTMLResponse)
def connect(request: Request, c: str = ""):
    """Landing page for the button in the bot. Shows which Telegram account will receive the alerts."""
    row = db.peek_connect_code(c)
    if not row:
        return page("<p>This link has expired. Open the bot and press Start again.</p>")
    if db.is_full() and not db.user_by_chat(row["chat_id"]):
        return page(FULL_PAGE)
    request.session["connect_code"] = c
    return page(
        f"""<h1>Connect Gmail</h1>
<p>Alerts will be sent to Telegram account <b>{escape(row['tg_name'])}</b>.</p>
<p><small>Only continue if that is you. If someone sent you this link, close this page.</small></p>
<p><a class="btn" href="/auth/google">Continue with Google</a></p>"""
    )


@app.get("/auth/google")
def auth_google(request: Request):
    flow = gmail.build_flow()
    url, state = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="true")
    request.session["oauth_state"] = state
    request.session["code_verifier"] = flow.code_verifier
    return RedirectResponse(url)


@app.get("/auth/callback")
def auth_callback(request: Request):
    if request.query_params.get("error") or request.query_params.get("state") != request.session.get("oauth_state"):
        return page("<p>Sign-in was cancelled or failed. <a href='/'>Try again</a></p>")
    flow = gmail.build_flow()
    flow.code_verifier = request.session.get("code_verifier")
    flow.fetch_token(code=request.query_params.get("code"))
    creds = flow.credentials
    if not creds.refresh_token:
        return page("<p>Google did not grant offline access. Remove this app from your Google account "
                    "permissions and try again.</p>")
    svc = gmail.service_for(creds.refresh_token)
    profile = svc.users().getProfile(userId="me").execute()
    if db.is_full() and not db.user_exists(profile["emailAddress"]):
        gmail.revoke_token(creds.refresh_token)  # we are not keeping this account, so drop its access
        return page(FULL_PAGE)
    uid = db.upsert_user(profile["emailAddress"], crypto.encrypt(creds.refresh_token), profile["historyId"])
    request.session.pop("oauth_state", None)
    request.session.pop("code_verifier", None)
    request.session["uid"] = uid
    code = request.session.pop("connect_code", None)
    if code:
        chat_id = db.consume_connect_code(code, uid)
        if chat_id:
            telegram.send_menu(chat_id, f"✅ All set. {escape(profile['emailAddress'])} is connected. "
                                        "You'll get a message here when a placement or internship email arrives.")
            if config.FRONTEND_URL:
                return RedirectResponse(f"{config.FRONTEND_URL}/done.html")
            return page("<h1>✅ Done</h1><p>You can close this page and go back to Telegram. "
                        "Nothing else to do.</p><p><small><a href='/dashboard'>Settings</a></small></p>")
    return RedirectResponse("/dashboard")


def _user(request: Request):
    uid = request.session.get("uid")
    return db.get_user(uid) if uid else None


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    user = _user(request)
    if not user:
        return RedirectResponse("/")
    linked = user["telegram_chat_id"] is not None
    if linked:
        tg = "<p>✅ Telegram is linked and verified.</p>"
    else:
        tg = "<p>Telegram is not linked yet. Notifications start only after you link and verify it.</p>"
    link_btn = '<form method="post" action="/telegram/link"><button class="btn">%s</button></form>' % (
        "Re-link Telegram" if linked else "Link Telegram"
    )
    if user["monitoring"]:
        state = "<p>Monitoring is <b>on</b>.</p>"
        toggle = '<form method="post" action="/monitoring/off"><button class="btn grey">Pause</button></form>'
    else:
        state = "<p>Monitoring is <b>paused</b>.</p>"
        toggle = '<form method="post" action="/monitoring/on"><button class="btn">Resume</button></form>'
    return page(
        f"""<h1>Placement Alerts</h1><p>Signed in as <b>{escape(user['google_email'])}</b></p>
<div class="box"><h3>Telegram</h3>{tg}{link_btn}</div>
<div class="box"><h3>Monitoring</h3>{state}{toggle}</div>
<div class="box"><h3>Stop and delete</h3><small>Removes your account record and markers. Also revoke access in your
Google account settings.</small><br><br>
<form method="post" action="/delete"><button class="btn red">Delete everything</button></form></div>
<form method="post" action="/logout"><button class="btn grey">Sign out</button></form>"""
    )


@app.post("/telegram/link", response_class=HTMLResponse)
def telegram_link(request: Request):
    _same_origin(request)
    user = _user(request)
    if not user:
        return RedirectResponse("/", status_code=303)
    code = db.create_link_code(user["id"])
    url = f"https://t.me/{config.TELEGRAM_BOT_USERNAME}?start={code}"
    return page(
        f"""<h1>Link Telegram</h1><p>Open the bot and press <b>Start</b>. This one-time link expires in 10 minutes
and only works once.</p><p><a class="btn" href="{escape(url)}">Open Telegram</a></p>
<p><small>After pressing Start you will get a confirmation message.</small></p>
<p><a href="/dashboard">Back</a></p>"""
    )


@app.post("/monitoring/{state}")
def monitoring(request: Request, state: str):
    _same_origin(request)
    user = _user(request)
    if user and state in ("on", "off"):
        db.set_monitoring(user["id"], state == "on")
    return RedirectResponse("/dashboard", status_code=303)


@app.post("/logout")
def logout(request: Request):
    _same_origin(request)
    request.session.clear()
    return RedirectResponse(config.FRONTEND_URL or "/", status_code=303)


@app.post("/delete")
def delete(request: Request):
    _same_origin(request)
    user = _user(request)
    if user:
        gmail.delete_account(user)  # revokes Google access, then removes our records
    request.session.clear()
    return RedirectResponse("/", status_code=303)
