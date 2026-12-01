"""Gmail access: OAuth flow, new-message discovery, in-memory message fetch."""
import base64
import html
import logging
import re
from dataclasses import dataclass

import httpx
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from . import config, crypto, db

log = logging.getLogger(__name__)

SKIP_LABELS = {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "SPAM", "DRAFT", "SENT"}


class HistoryExpired(Exception):
    """Gmail no longer has the stored cursor, so mail between then and now cannot be listed."""


@dataclass
class Email:
    id: str
    sender: str
    subject: str
    date: str
    body: str


def build_flow() -> Flow:
    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": config.GOOGLE_CLIENT_ID,
                "client_secret": config.GOOGLE_CLIENT_SECRET,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=config.GOOGLE_SCOPES,
    )
    flow.redirect_uri = f"{config.BASE_URL}/auth/callback"
    return flow


def service_for(refresh_token: str):
    creds = Credentials(
        None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=config.GOOGLE_CLIENT_ID,
        client_secret=config.GOOGLE_CLIENT_SECRET,
        scopes=config.GOOGLE_SCOPES,
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def current_history_id(svc) -> str:
    return svc.users().getProfile(userId="me").execute()["historyId"]


def new_message_ids(svc, start_history_id: str) -> tuple[list[str], str]:
    """Message ids added to INBOX since start_history_id, and the new cursor."""
    ids: list[str] = []
    seen: set[str] = set()
    page = None
    latest = start_history_id
    try:
        while True:
            resp = (
                svc.users()
                .history()
                .list(
                    userId="me",
                    startHistoryId=start_history_id,
                    historyTypes=["messageAdded"],
                    labelId="INBOX",
                    pageToken=page,
                )
                .execute()
            )
            latest = resp.get("historyId", latest)
            for h in resp.get("history", []):
                for added in h.get("messagesAdded", []):
                    m = added["message"]
                    if m["id"] in seen or SKIP_LABELS & set(m.get("labelIds", [])):
                        continue
                    seen.add(m["id"])
                    ids.append(m["id"])
            page = resp.get("nextPageToken")
            if not page:
                break
    except HttpError as e:
        if e.resp.status == 404:  # cursor too old; the caller must tell the student about the gap
            raise HistoryExpired() from e
        raise
    return ids, latest


def fetch_email(svc, message_id: str) -> Email:
    msg = svc.users().messages().get(userId="me", id=message_id, format="full").execute()
    headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
    body = _extract_body(msg["payload"])
    return Email(
        id=message_id,
        sender=headers.get("from", ""),
        subject=headers.get("subject", "(no subject)"),
        date=headers.get("date", ""),
        body=body[: config.MAX_BODY_CHARS],
    )


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _walk(payload):
    yield payload
    for p in payload.get("parts", []) or []:
        yield from _walk(p)


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", raw)
    # keep link targets: the exam/meeting URL is often only in an href
    raw = re.sub(r'(?is)<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"\2 (\1)", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
    return re.sub(r"\n\s*\n+", "\n", raw).strip()


def _extract_body(payload) -> str:
    plain, rich = [], []
    for part in _walk(payload):
        data = part.get("body", {}).get("data")
        if not data:
            continue
        mime = part.get("mimeType", "")
        if mime == "text/plain":
            plain.append(_decode(data))
        elif mime == "text/html":
            rich.append(html_to_text(_decode(data)))
    return "\n".join(plain) if plain else "\n".join(rich)


def revoke_token(refresh_token: str) -> bool:
    """Ask Google to invalidate the refresh token. Best effort: returns False if it could not."""
    try:
        r = httpx.post("https://oauth2.googleapis.com/revoke", data={"token": refresh_token}, timeout=15)
        return r.status_code == 200
    except Exception:
        log.warning("Google token revocation failed", exc_info=False)
        return False


def delete_account(user) -> None:
    """Revoke the student's Google access, then remove every stored record."""
    try:
        revoke_token(crypto.decrypt(user["refresh_token_enc"]))
    except Exception:
        log.warning("could not decrypt token for revocation (user %s)", user["id"])
    db.delete_user(user["id"])
