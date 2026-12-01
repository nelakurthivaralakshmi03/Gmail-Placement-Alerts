"""Verify the whole setup and configure the Telegram bot's profile.

Usage:  python scripts/check_setup.py
Prints OK / FIX lines. Secrets are never printed.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from app import config

problems = 0


def ok(msg):
    print(f"  OK   {msg}")


def fix(msg):
    global problems
    problems += 1
    print(f"  FIX  {msg}")


print("Settings in .env")
for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_USERNAME",
             "GROQ_API_KEY", "SECRET_KEY", "TOKEN_ENCRYPTION_KEY"):
    (ok if getattr(config, name) else fix)(f"{name} is {'set' if getattr(config, name) else 'EMPTY'}")
if config.SECRET_KEY == "dev-only-change-me":
    fix("SECRET_KEY is still the development default")
if config.GOOGLE_CLIENT_ID and not config.GOOGLE_CLIENT_ID.endswith(".apps.googleusercontent.com"):
    fix("GOOGLE_CLIENT_ID should end with .apps.googleusercontent.com")
if config.BASE_URL.startswith("https://"):
    ok(f"BASE_URL is HTTPS ({config.BASE_URL}); Telegram will show a real Connect button")
else:
    print(f"  NOTE BASE_URL is {config.BASE_URL}: fine for local tests; students need a public https:// address")
print(f"  NOTE Google redirect URI must be exactly: {config.BASE_URL}/auth/callback")

print("\nTelegram")
if config.TELEGRAM_BOT_TOKEN:
    api = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"
    try:
        r = httpx.get(f"{api}/getMe", timeout=15)
        if r.status_code == 200:
            real = r.json()["result"]["username"]
            ok(f"bot token valid: @{real}")
            if real.lower() != config.TELEGRAM_BOT_USERNAME.lower():
                fix(f"TELEGRAM_BOT_USERNAME is '{config.TELEGRAM_BOT_USERNAME}' but the bot is '{real}'")
            for method, text in (
                ("setMyShortDescription", "Get a Telegram alert when a placement or internship email reaches your Gmail."),
                ("setMyDescription", "Never miss an exam, interview, shortlist or offer email.\n\n"
                                     "Tap START, then Connect Gmail. Read-only access. I only read new emails to spot "
                                     "placement mail, send you a short summary, and discard the email."),
            ):
                res = httpx.post(f"{api}/{method}", json={"description" if "Short" not in method else "short_description": text}, timeout=15)
                (ok if res.status_code == 200 else fix)(f"{method} -> {res.status_code}")
        else:
            fix("bot token rejected by Telegram (401). Get the current token from @BotFather -> /mybots -> API Token")
    except httpx.HTTPError as e:
        fix(f"cannot reach Telegram: {type(e).__name__}")

print("\nGroq")
if config.GROQ_API_KEY:
    try:
        r = httpx.get("https://api.groq.com/openai/v1/models",
                      headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, timeout=15)
        if r.status_code == 200:
            ids = [m["id"] for m in r.json()["data"]]
            ok("Groq key valid")
            (ok if config.GROQ_MODEL in ids else fix)(
                f"model '{config.GROQ_MODEL}' " + ("is available" if config.GROQ_MODEL in ids
                                                    else "is NOT available. Choose one of: " + ", ".join(ids)))
        else:
            fix(f"Groq key rejected ({r.status_code})")
    except httpx.HTTPError as e:
        fix(f"cannot reach Groq: {type(e).__name__}")

print("\n" + ("All good." if problems == 0 else f"{problems} thing(s) to fix."))
sys.exit(1 if problems else 0)
