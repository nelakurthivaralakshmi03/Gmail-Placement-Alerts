"""Telegram: sending notifications, and the bot loop that verifies account linking."""
import html
import logging
import time

import httpx

from . import config, db, gmail
from .classifier import Result
from .gmail import Email

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"

LABELS = {
    "online_exam": "Online exam",
    "coding_assessment": "Coding assessment",
    "aptitude_test": "Aptitude test",
    "technical_assessment": "Technical assessment",
    "interview_invite": "Interview invitation",
    "interview_schedule": "Interview schedule",
    "hr_interview": "HR interview",
    "technical_interview": "Technical interview",
    "group_discussion": "Group discussion",
    "shortlisting": "Shortlisted",
    "deadline": "Deadline",
    "job_offer": "Job offer",
    "internship_selection": "Internship selection",
    "other_placement": "Placement update",
}


def _e(s: str) -> str:
    return html.escape(s, quote=False)


def format_message(email: Email, r: Result) -> str:
    title = LABELS.get(r.category, "Placement update")
    lines = [f"<b>{_e(title)}</b>" + (f" — {_e(r.company)}" if r.company else "")]
    if r.summary:
        lines.append(_e(r.summary))
    lines.append("")
    rows = [
        ("Event", r.event_name),
        ("Type", r.interview_type),
        ("Date", r.date),
        ("Time", r.time),
        ("Deadline", r.deadline),
        ("Location", r.location),
    ]
    for label, value in rows:
        if value:
            lines.append(f"<b>{label}:</b> {_e(value)}")
    for link in r.links:
        lines.append(f"<b>Link:</b> {_e(link)}")
    if r.instructions:
        lines.append("")
        lines.append("<b>Instructions:</b>")
        lines.extend(f"• {_e(i)}" for i in r.instructions)
    if r.needs_check:
        lines.append("")
        lines.append("⚠️ Some details are unclear or unusual. Please check the original email.")
    lines.append("")
    lines.append(f"<i>From: {_e(email.sender)}\nSubject: {_e(email.subject)}</i>")
    return "\n".join(lines)[:4000]


def btn(text: str, data: str | None = None, url: str | None = None) -> dict:
    return {"text": text, **({"url": url} if url else {"callback_data": data})}


def send(chat_id: int, text: str, html_mode: bool = True, keyboard: list[list[dict]] | None = None) -> None:
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    if html_mode:
        payload["parse_mode"] = "HTML"
    r = httpx.post(API.format(token=config.TELEGRAM_BOT_TOKEN, method="sendMessage"), json=payload, timeout=20)
    if r.status_code == 403:  # user blocked the bot: stop trying until they relink
        db.unlink_telegram_chat(chat_id)
        raise PermissionError("Telegram chat blocked the bot")
    if r.status_code >= 400:
        log.error("Telegram sendMessage failed (%s): %s", r.status_code, r.json().get("description", ""))
    r.raise_for_status()


def _is_local_url(url: str) -> bool:
    """Telegram refuses localhost links in inline buttons (HTTP 400)."""
    return not url.startswith("https://") and ("localhost" in url or "127.0.0.1" in url)


def _tg_name(sender: dict) -> str:
    name = sender.get("first_name", "") + (f" (@{sender['username']})" if sender.get("username") else "")
    return name.strip() or "this Telegram account"


def send_connect(chat_id: int, sender: dict) -> None:
    if db.is_full():
        return send(chat_id, "Thanks for your interest! The pilot is full right now. "
                             "Please try again later.", html_mode=False)
    code = db.create_connect_code(chat_id, _tg_name(sender))
    url = f"{config.BASE_URL}/connect?c={code}"
    intro = (
        "Hi! Tap the button to connect your Gmail (read-only). It takes about 20 seconds. "
        "I'll message you here as soon as a placement or internship email arrives.\n\n"
        "I only read new emails to spot placement mail, then discard them."
    )
    if _is_local_url(url):
        # Local testing only: no button possible, so give the link to copy into the browser.
        send(chat_id, intro + "\n\n(Test mode: copy this link into your browser)\n" + url, html_mode=False)
    else:
        send(chat_id, intro, keyboard=[[btn("Connect Gmail", url=url)]])


def send_menu(chat_id: int, intro: str = "") -> None:
    """Tap-only menu: students never need to type a command."""
    user = db.user_by_chat(chat_id)
    if not user:
        return send_connect(chat_id, {})
    if user["monitoring"]:
        status, toggle = "Monitoring is <b>on</b>.", btn("⏸ Pause alerts", "pause")
    else:
        status, toggle = "Monitoring is <b>paused</b>.", btn("▶️ Resume alerts", "resume")
    text = (intro + "\n\n" if intro else "") + f"{status}\nConnected: {_e(user['google_email'])}"
    send(chat_id, text, keyboard=[[toggle], [btn("🗑 Delete my data", "delete")]])


def _handle_callback(cq: dict) -> None:
    chat_id = cq["message"]["chat"]["id"]
    data = cq.get("data", "")
    httpx.post(API.format(token=config.TELEGRAM_BOT_TOKEN, method="answerCallbackQuery"),
               json={"callback_query_id": cq["id"]}, timeout=10)
    user = db.user_by_chat(chat_id)
    if not user:
        return send_connect(chat_id, cq.get("from") or {})
    if data in ("pause", "resume"):
        db.set_monitoring(user["id"], data == "resume")
        send_menu(chat_id, "Done." if data == "resume" else "Paused. You won't get alerts until you resume.")
    elif data == "delete":
        send(chat_id, "Delete your account data? Monitoring stops and you'll need to connect again to restart.",
             keyboard=[[btn("Yes, delete", "delete_yes"), btn("Cancel", "menu")]])
    elif data == "delete_yes":
        gmail.delete_account(user)  # revokes Google access, then removes our records
        send(chat_id, "Deleted. Google access for this app has been revoked. "
                      "Tap Menu any time to connect again.", html_mode=False)
    else:
        send_menu(chat_id)


def _handle_update(update: dict) -> None:
    if update.get("callback_query"):
        return _handle_callback(update["callback_query"])
    msg = update.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat = msg.get("chat") or {}
    if chat.get("type") != "private" or not text:
        return
    chat_id = chat["id"]
    parts = text.split(maxsplit=1)
    if parts[0].startswith("/start") and len(parts) == 2 and parts[1].strip().startswith("su_"):
        # Deep link from the website sign-up form: remember who this chat belongs to, then continue.
        name = db.attach_signup_chat(parts[1].strip()[3:], chat_id)
        sender = msg.get("from") or {}
        if name:
            send(chat_id, f"Welcome, {_e(name.split()[0])}! 🎉 You're registered.")
        if db.user_by_chat(chat_id):
            send_menu(chat_id)
        else:
            send_connect(chat_id, sender)
    elif parts[0].startswith("/start") and len(parts) == 2:  # legacy dashboard deep link
        email = db.redeem_link_code(parts[1].strip(), chat_id)
        if email:
            send_menu(chat_id, f"✅ Verified. This chat is linked to {_e(email)}.")
        else:
            send(chat_id, "That link code is invalid or expired. Please generate a new one from the website.")
    else:
        # Telegram's own Start button sends "/start"; any other message simply shows the buttons.
        send_menu(chat_id)


def poll_forever() -> None:
    """Long-poll the bot for button taps and messages."""
    offset = 0
    while True:
        try:
            r = httpx.get(
                API.format(token=config.TELEGRAM_BOT_TOKEN, method="getUpdates"),
                params={"timeout": 30, "offset": offset, "allowed_updates": '["message","callback_query"]'},
                timeout=40,
            )
            r.raise_for_status()
            for upd in r.json().get("result", []):
                offset = upd["update_id"] + 1
                try:
                    _handle_update(upd)
                except Exception:
                    log.exception("telegram update failed")
        except Exception:
            log.exception("telegram polling error")
            time.sleep(5)
