"""Storage. Deliberately minimal: account/config rows and duplicate markers.

No email subjects, bodies, senders or extracted details are ever stored.
"""
import hashlib
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    google_email TEXT UNIQUE NOT NULL,
    refresh_token_enc TEXT NOT NULL,
    telegram_chat_id INTEGER,
    history_id TEXT,
    monitoring INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS link_codes (
    code TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS connect_codes (
    code TEXT PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    tg_name TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS signups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT UNIQUE NOT NULL,
    college TEXT NOT NULL DEFAULT '',
    token TEXT UNIQUE NOT NULL,
    chat_id INTEGER,
    waitlisted INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS failures (
    user_id INTEGER NOT NULL,
    msg_hash TEXT NOT NULL,
    n INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    PRIMARY KEY (user_id, msg_hash)
);
CREATE TABLE IF NOT EXISTS processed (
    user_id INTEGER NOT NULL,
    msg_hash TEXT NOT NULL,
    ts INTEGER NOT NULL,
    PRIMARY KEY (user_id, msg_hash)
);
"""


@contextmanager
def conn():
    os.makedirs(os.path.dirname(config.DB_PATH) or ".", exist_ok=True)
    with _lock:
        c = sqlite3.connect(config.DB_PATH)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()


def init() -> None:
    with conn() as c:
        c.executescript(SCHEMA)


def upsert_user(google_email: str, refresh_token_enc: str, history_id: str | None) -> int:
    with conn() as c:
        row = c.execute("SELECT id FROM users WHERE google_email=?", (google_email,)).fetchone()
        if row:
            c.execute(
                "UPDATE users SET refresh_token_enc=?, monitoring=1 WHERE id=?",
                (refresh_token_enc, row["id"]),
            )
            return row["id"]
        cur = c.execute(
            "INSERT INTO users (google_email, refresh_token_enc, history_id, created_at) VALUES (?,?,?,?)",
            (google_email, refresh_token_enc, history_id, int(time.time())),
        )
        return cur.lastrowid


def count_users() -> int:
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def is_full() -> bool:
    return config.MAX_USERS > 0 and count_users() >= config.MAX_USERS


def user_exists(google_email: str) -> bool:
    with conn() as c:
        return c.execute("SELECT 1 FROM users WHERE google_email=?", (google_email,)).fetchone() is not None


def record_failure(user_id: int, message_id: str) -> int:
    """Count a failed attempt for one email (hash only). Returns the new attempt count."""
    h = _h(message_id)
    with conn() as c:
        c.execute(
            "INSERT INTO failures (user_id, msg_hash, n, ts) VALUES (?,?,1,?) "
            "ON CONFLICT(user_id, msg_hash) DO UPDATE SET n=n+1, ts=excluded.ts",
            (user_id, h, int(time.time())),
        )
        return c.execute("SELECT n FROM failures WHERE user_id=? AND msg_hash=?", (user_id, h)).fetchone()["n"]


def clear_failure(user_id: int, message_id: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM failures WHERE user_id=? AND msg_hash=?", (user_id, _h(message_id)))


def get_user(user_id: int):
    with conn() as c:
        return c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


def user_by_chat(chat_id: int):
    with conn() as c:
        return c.execute("SELECT * FROM users WHERE telegram_chat_id=?", (chat_id,)).fetchone()


def active_users():
    with conn() as c:
        return c.execute(
            "SELECT * FROM users WHERE monitoring=1 AND telegram_chat_id IS NOT NULL"
        ).fetchall()


def set_monitoring(user_id: int, on: bool) -> None:
    with conn() as c:
        c.execute("UPDATE users SET monitoring=? WHERE id=?", (1 if on else 0, user_id))


def set_history(user_id: int, history_id: str) -> None:
    with conn() as c:
        c.execute("UPDATE users SET history_id=? WHERE id=?", (history_id, user_id))


def delete_user(user_id: int) -> None:
    with conn() as c:
        row = c.execute("SELECT telegram_chat_id FROM users WHERE id=?", (user_id,)).fetchone()
        if row and row["telegram_chat_id"] is not None:
            c.execute("DELETE FROM signups WHERE chat_id=?", (row["telegram_chat_id"],))  # name + phone go too
        c.execute("DELETE FROM users WHERE id=?", (user_id,))
        c.execute("DELETE FROM link_codes WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM processed WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM failures WHERE user_id=?", (user_id,))


# --- Website sign-ups (name + mobile number), tied to a Telegram chat through a one-time deep link ---

def create_signup(name: str, phone: str, college: str, waitlisted: bool) -> str:
    """Create or refresh the sign-up for this phone number. Returns the one-time Telegram deep-link token."""
    token = secrets.token_urlsafe(9)
    with conn() as c:
        row = c.execute("SELECT id FROM signups WHERE phone=?", (phone,)).fetchone()
        if row:
            c.execute("UPDATE signups SET name=?, college=?, token=?, waitlisted=? WHERE id=?",
                      (name, college, token, 1 if waitlisted else 0, row["id"]))
        else:
            c.execute("INSERT INTO signups (name, phone, college, token, waitlisted, created_at) VALUES (?,?,?,?,?,?)",
                      (name, phone, college, token, 1 if waitlisted else 0, int(time.time())))
    return token


def attach_signup_chat(token: str, chat_id: int) -> str | None:
    """Bind a sign-up to the Telegram chat that opened its link. Returns the person's name, or None."""
    with conn() as c:
        row = c.execute("SELECT id, name FROM signups WHERE token=?", (token,)).fetchone()
        if not row:
            return None
        c.execute("UPDATE signups SET chat_id=NULL WHERE chat_id=?", (chat_id,))
        c.execute("UPDATE signups SET chat_id=? WHERE id=?", (chat_id, row["id"]))
        return row["name"]


def count_signups() -> int:
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM signups").fetchone()[0]


# --- Telegram linking (dashboard flow) (one-time code verification) ---

def create_link_code(user_id: int) -> str:
    code = secrets.token_urlsafe(9)
    with conn() as c:
        c.execute("DELETE FROM link_codes WHERE user_id=?", (user_id,))
        c.execute(
            "INSERT INTO link_codes (code, user_id, expires_at) VALUES (?,?,?)",
            (code, user_id, int(time.time()) + config.LINK_CODE_TTL_SECONDS),
        )
    return code


def redeem_link_code(code: str, chat_id: int) -> str | None:
    """Single-use. Returns the verified Google email, or None if invalid/expired."""
    with conn() as c:
        row = c.execute("SELECT * FROM link_codes WHERE code=?", (code,)).fetchone()
        if not row:
            return None
        c.execute("DELETE FROM link_codes WHERE code=?", (code,))
        if row["expires_at"] < time.time():
            return None
        # A Telegram account belongs to one student only.
        c.execute("UPDATE users SET telegram_chat_id=NULL WHERE telegram_chat_id=?", (chat_id,))
        # history_id reset: monitoring starts from the moment of linking, no replay of older mail.
        c.execute(
            "UPDATE users SET telegram_chat_id=?, history_id=NULL WHERE id=?", (chat_id, row["user_id"])
        )
        user = c.execute("SELECT google_email FROM users WHERE id=?", (row["user_id"],)).fetchone()
        return user["google_email"] if user else None


# --- Bot-first connect flow: the code is created for a chat, then bound to the Google account ---

def create_connect_code(chat_id: int, tg_name: str) -> str:
    code = secrets.token_urlsafe(12)
    with conn() as c:
        c.execute("DELETE FROM connect_codes WHERE chat_id=?", (chat_id,))
        c.execute(
            "INSERT INTO connect_codes (code, chat_id, tg_name, expires_at) VALUES (?,?,?,?)",
            (code, chat_id, tg_name, int(time.time()) + config.LINK_CODE_TTL_SECONDS),
        )
    return code


def peek_connect_code(code: str):
    """Valid, unexpired code row (not consumed), else None."""
    with conn() as c:
        row = c.execute("SELECT * FROM connect_codes WHERE code=?", (code,)).fetchone()
    return row if row and row["expires_at"] >= time.time() else None


def consume_connect_code(code: str, user_id: int) -> int | None:
    """Single-use: binds the code's Telegram chat to user_id. Returns chat_id or None."""
    with conn() as c:
        row = c.execute("SELECT * FROM connect_codes WHERE code=?", (code,)).fetchone()
        if not row:
            return None
        c.execute("DELETE FROM connect_codes WHERE code=?", (code,))
        if row["expires_at"] < time.time():
            return None
        c.execute("UPDATE users SET telegram_chat_id=NULL WHERE telegram_chat_id=?", (row["chat_id"],))
        c.execute(
            "UPDATE users SET telegram_chat_id=?, history_id=NULL WHERE id=?", (row["chat_id"], user_id)
        )
        return row["chat_id"]


def unlink_telegram_chat(chat_id: int) -> None:
    with conn() as c:
        c.execute("UPDATE users SET telegram_chat_id=NULL WHERE telegram_chat_id=?", (chat_id,))


# --- Duplicate-check marker ---

def _h(message_id: str) -> str:
    return hashlib.sha256(message_id.encode()).hexdigest()


def already_processed(user_id: int, message_id: str) -> bool:
    with conn() as c:
        return (
            c.execute(
                "SELECT 1 FROM processed WHERE user_id=? AND msg_hash=?", (user_id, _h(message_id))
            ).fetchone()
            is not None
        )


def mark_processed(user_id: int, message_id: str) -> None:
    with conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO processed (user_id, msg_hash, ts) VALUES (?,?,?)",
            (user_id, _h(message_id), int(time.time())),
        )


def prune_markers() -> None:
    cutoff = int(time.time()) - config.MARKER_RETENTION_DAYS * 86400
    with conn() as c:
        c.execute("DELETE FROM processed WHERE ts < ?", (cutoff,))
        c.execute("DELETE FROM failures WHERE ts < ?", (cutoff,))
