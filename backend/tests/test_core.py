from types import SimpleNamespace

import pytest

from app import classifier, config, db, gmail, telegram
from app.gmail import Email


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    db.init()


def _email():
    return Email(id="m1", sender="HR <hr@acme.com>", subject="Online test <Round 1>", date="", body="body")


def test_parse_result_ignores_unknown_and_coerces():
    r = classifier.parse_result({"relevant": True, "category": "online_exam", "links": "oops",
                                 "company": None, "junk": 1, "summary": "s"})
    assert r.notify and r.links == [] and r.company == ""


def test_rejection_and_irrelevant_do_not_notify():
    assert not classifier.parse_result({"relevant": True, "category": "rejection", "summary": ""}).notify
    assert not classifier.parse_result({"relevant": False, "category": "not_placement", "summary": ""}).notify


def test_message_only_contains_present_fields_and_escapes_html():
    r = classifier.parse_result({"relevant": True, "category": "online_exam", "company": "Acme",
                                 "date": "12 Dec 2026", "links": ["https://x.test/t"], "summary": "Test"})
    msg = telegram.format_message(_email(), r)
    assert "Acme" in msg and "12 Dec 2026" in msg and "https://x.test/t" in msg
    assert "Time:" not in msg and "Location:" not in msg
    assert "&lt;Round 1&gt;" in msg


def test_link_code_is_single_use_and_binds_chat():
    uid = db.upsert_user("a@x.com", "enc", "1")
    code = db.create_link_code(uid)
    assert db.redeem_link_code(code, 555) == "a@x.com"
    assert db.redeem_link_code(code, 666) is None
    assert db.get_user(uid)["telegram_chat_id"] == 555


def test_expired_code_rejected(monkeypatch):
    uid = db.upsert_user("a@x.com", "enc", "1")
    code = db.create_link_code(uid)
    monkeypatch.setattr("time.time", lambda: 10**10)
    assert db.redeem_link_code(code, 1) is None


def test_chat_belongs_to_one_student():
    a, b = db.upsert_user("a@x.com", "e", "1"), db.upsert_user("b@x.com", "e", "1")
    db.redeem_link_code(db.create_link_code(a), 7)
    db.redeem_link_code(db.create_link_code(b), 7)
    assert db.get_user(a)["telegram_chat_id"] is None and db.get_user(b)["telegram_chat_id"] == 7


def test_duplicate_marker_stores_hash_only():
    uid = db.upsert_user("a@x.com", "e", "1")
    assert not db.already_processed(uid, "msg-abc")
    db.mark_processed(uid, "msg-abc")
    assert db.already_processed(uid, "msg-abc")
    with db.conn() as c:
        assert "msg-abc" not in str(dict(c.execute("SELECT * FROM processed").fetchone()))


def test_html_to_text_keeps_links():
    t = gmail.html_to_text('<p>Take it <a href="https://x.test/a">here</a></p><style>p{}</style>')
    assert "https://x.test/a" in t and "p{}" not in t


def test_delete_user_removes_everything():
    uid = db.upsert_user("a@x.com", "e", "1")
    db.mark_processed(uid, "m")
    db.create_link_code(uid)
    db.delete_user(uid)
    with db.conn() as c:
        for t in ("users", "processed", "link_codes"):
            assert c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0


def test_connect_code_binds_chat_once_and_expires(monkeypatch):
    uid = db.upsert_user("a@x.com", "e", "1")
    code = db.create_connect_code(42, "Asha (@asha)")
    assert db.peek_connect_code(code)["tg_name"] == "Asha (@asha)"
    assert db.consume_connect_code(code, uid) == 42
    assert db.get_user(uid)["telegram_chat_id"] == 42 and db.get_user(uid)["history_id"] is None
    assert db.consume_connect_code(code, uid) is None  # single use
    old = db.create_connect_code(43, "x")
    monkeypatch.setattr("time.time", lambda: 10**10)
    assert db.peek_connect_code(old) is None and db.consume_connect_code(old, uid) is None


def _bot(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "send", lambda chat_id, text, html_mode=True, keyboard=None: sent.append((chat_id, text, keyboard)))
    monkeypatch.setattr(telegram.httpx, "post", lambda *a, **k: None)
    return sent


def test_new_chat_gets_connect_button_without_typing_commands(monkeypatch):
    sent = _bot(monkeypatch)
    monkeypatch.setattr(config, "BASE_URL", "https://alerts.example.com")
    telegram._handle_update({"message": {"text": "/start", "chat": {"id": 9, "type": "private"},
                                         "from": {"first_name": "Asha"}}})
    telegram._handle_update({"message": {"text": "hello", "chat": {"id": 9, "type": "private"}}})  # any text works
    assert all("/connect?c=" in m[2][0][0]["url"] for m in sent) and len(sent) == 2


def test_menu_buttons_pause_resume_delete(monkeypatch):
    sent = _bot(monkeypatch)
    uid = db.upsert_user("a@x.com", "e", "1")
    db.consume_connect_code(db.create_connect_code(5, "A"), uid)
    cb = lambda d: telegram._handle_update({"callback_query": {"id": "1", "data": d, "message": {"chat": {"id": 5}}}})
    cb("pause")
    assert db.get_user(uid)["monitoring"] == 0
    cb("resume")
    assert db.get_user(uid)["monitoring"] == 1
    cb("delete")
    assert db.get_user(uid) is not None  # needs confirmation
    cb("delete_yes")
    assert db.get_user(uid) is None


def test_groq_provider(monkeypatch):
    class Resp:
        def raise_for_status(self): pass
        def json(self):
            return {"choices": [{"message": {"content": '{"relevant": true, "category": "job_offer", "summary": "x"}'}}]}

    seen = {}
    monkeypatch.setattr(classifier.httpx, "post", lambda url, **k: seen.update(url=url, **k) or Resp())
    assert classifier.classify(_email()).notify
    assert "groq.com" in seen["url"] and seen["json"]["response_format"] == {"type": "json_object"}


def test_groq_unparseable_reply_fails_open_and_strips_code_fences(monkeypatch):
    class Resp:
        def __init__(self, content): self.content = content
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": self.content}}]}

    fenced = '```json\n{"relevant": true, "category": "online_exam", "company": "Acme", "summary": "x"}\n```'
    monkeypatch.setattr(classifier.httpx, "post", lambda *a, **k: Resp(fenced))
    assert classifier.classify(_email()).company == "Acme"
    monkeypatch.setattr(classifier.httpx, "post", lambda *a, **k: Resp("not json"))
    r = classifier.classify(_email())
    assert r.notify and r.needs_check  # unsure -> notify with a warning


def test_local_base_url_sends_plain_link_not_button(monkeypatch):
    sent = _bot(monkeypatch)
    monkeypatch.setattr(config, "BASE_URL", "http://localhost:8000")
    telegram.send_connect(1, {"first_name": "A"})
    assert sent[0][2] is None and "http://localhost:8000/connect?c=" in sent[0][1]
    monkeypatch.setattr(config, "BASE_URL", "https://alerts.example.com")
    telegram.send_connect(1, {"first_name": "A"})
    assert sent[1][2][0][0]["url"].startswith("https://alerts.example.com/connect?c=")


def test_logs_never_contain_the_bot_token(monkeypatch, capsys):
    import logging
    from app import main  # installs the redaction filter on root handlers

    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:SECRETTOKEN")
    log = logging.getLogger("app.telegram")
    try:
        raise RuntimeError("401 for url https://api.telegram.org/bot123:SECRETTOKEN/getUpdates")
    except RuntimeError:
        log.exception("telegram polling error")
    assert "SECRETTOKEN" not in capsys.readouterr().err


# --- pilot hardening ---

def _worker_user(monkeypatch, ids, notify=True):
    """A linked user plus a fake Gmail/classifier/Telegram, so worker.process_user can run offline."""
    from app import worker
    uid = db.upsert_user("w@x.com", "enc", "1")
    db.consume_connect_code(db.create_connect_code(77, "W"), uid)
    db.set_history(uid, "10")
    sent = []
    monkeypatch.setattr(worker.crypto, "decrypt", lambda v: "tok")
    monkeypatch.setattr(worker.gmail, "service_for", lambda t: object())
    monkeypatch.setattr(worker.gmail, "new_message_ids", lambda svc, h: (list(ids), "20"))
    monkeypatch.setattr(worker.gmail, "fetch_email", lambda svc, m: Email(id=m, sender="a", subject="s", date="", body="b"))
    monkeypatch.setattr(worker.telegram, "send", lambda chat, text, **k: sent.append(text))
    return worker, uid, sent


def test_poison_email_is_retried_then_skipped_so_inbox_keeps_flowing(monkeypatch):
    worker, uid, sent = _worker_user(monkeypatch, ["bad", "good"])
    ok = classifier.parse_result({"relevant": True, "category": "online_exam", "summary": "S"})

    def classify(email):
        if email.id == "bad":
            raise RuntimeError("groq 400")
        return ok

    monkeypatch.setattr(worker.classifier, "classify", classify)
    for _ in range(config.MAX_EMAIL_RETRIES - 1):
        worker.process_user(db.get_user(uid))
        assert db.get_user(uid)["history_id"] == "10"  # cursor held while retrying
    worker.process_user(db.get_user(uid))  # final attempt: give up on "bad", then continue to "good"
    assert db.get_user(uid)["history_id"] == "20"
    assert db.already_processed(uid, "bad") and db.already_processed(uid, "good")
    assert any("couldn't read one new email" in t for t in sent)
    assert any("S" in t for t in sent)


def test_expired_history_cursor_warns_the_student(monkeypatch):
    worker, uid, sent = _worker_user(monkeypatch, [])

    def expired(svc, h):
        raise gmail.HistoryExpired()

    monkeypatch.setattr(worker.gmail, "new_message_ids", expired)
    monkeypatch.setattr(worker.gmail, "current_history_id", lambda svc: "99")
    worker.process_user(db.get_user(uid))
    assert db.get_user(uid)["history_id"] == "99"
    assert any("may have missed" in t for t in sent)


def test_user_cap_blocks_new_students_but_not_existing(monkeypatch):
    monkeypatch.setattr(config, "MAX_USERS", 2)
    db.upsert_user("a@x.com", "e", "1")
    assert not db.is_full()
    db.upsert_user("b@x.com", "e", "1")
    assert db.is_full() and db.user_exists("a@x.com") and not db.user_exists("c@x.com")
    sent = _bot(monkeypatch)
    telegram.send_connect(1, {"first_name": "New"})
    assert "full" in sent[0][1]


def test_delete_account_revokes_google_token_then_removes_data(monkeypatch):
    from app import crypto
    monkeypatch.setattr(config, "TOKEN_ENCRYPTION_KEY", "Zm9v" * 8 + "=")  # replaced below
    from cryptography.fernet import Fernet
    monkeypatch.setattr(config, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    uid = db.upsert_user("a@x.com", crypto.encrypt("refresh-123"), "1")
    revoked = []
    monkeypatch.setattr(gmail, "revoke_token", lambda t: revoked.append(t) or True)
    gmail.delete_account(db.get_user(uid))
    assert revoked == ["refresh-123"] and db.get_user(uid) is None


def test_production_refuses_weak_secret_key(monkeypatch):
    import importlib
    monkeypatch.setenv("BASE_URL", "https://alerts.example.com")
    monkeypatch.setenv("SECRET_KEY", "dev-only-change-me")
    with pytest.raises(RuntimeError):
        importlib.reload(config)
    monkeypatch.undo()
    importlib.reload(config)


def test_cross_site_post_is_blocked():
    from fastapi import HTTPException
    from app import main
    req = lambda h: SimpleNamespace(headers=h)
    main._same_origin(req({"origin": config.BASE_URL}))
    main._same_origin(req({}))
    with pytest.raises(HTTPException):
        main._same_origin(req({"origin": "https://evil.example"}))


def test_public_status_has_no_personal_data(monkeypatch):
    from app import main
    monkeypatch.setattr(config, "MAX_USERS", 3)
    db.upsert_user("a@x.com", "e", "1")
    s = main.status()
    assert s["used"] == 1 and s["spots_left"] == 2 and s["open"] is True
    assert "a@x.com" not in str(s)


# --- website sign-up ---

def _signup(**over):
    from app import main
    body = {"name": "Asha Rao", "phone": "+91 98765-43210", "college": "ABC College", "consent": True}
    body.update(over)
    main._signup_hits.clear()
    return main.signup(main.SignupIn(**body), SimpleNamespace(client=SimpleNamespace(host="1.2.3.4")))


def test_signup_stores_name_and_normalised_phone_and_returns_bot_link(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_USERNAME", "mybot")
    r = _signup()
    assert r["ok"] and r["bot_link"].startswith("https://t.me/mybot?start=su_")
    with db.conn() as c:
        row = c.execute("SELECT name, phone, college FROM signups").fetchone()
    assert (row["name"], row["phone"], row["college"]) == ("Asha Rao", "+919876543210", "ABC College")


def test_signup_rejects_bad_input_and_requires_consent():
    assert _signup(phone="12").status_code == 422
    assert _signup(name="A").status_code == 422
    assert _signup(consent=False).status_code == 422
    assert db.count_signups() == 0


def test_signup_when_full_goes_to_waitlist_without_bot_link(monkeypatch):
    monkeypatch.setattr(config, "MAX_USERS", 1)
    db.upsert_user("a@x.com", "e", "1")
    r = _signup()
    assert r["waitlisted"] and "bot_link" not in r and db.count_signups() == 1


def test_same_phone_updates_instead_of_duplicating():
    _signup()
    _signup(name="Asha R")
    assert db.count_signups() == 1


def test_bot_deep_link_binds_signup_chat_and_delete_removes_phone(monkeypatch):
    sent = _bot(monkeypatch)
    monkeypatch.setattr(config, "BASE_URL", "https://alerts.example.com")
    token = db.create_signup("Asha Rao", "+919876543210", "", False)
    telegram._handle_update({"message": {"text": "/start su_" + token, "chat": {"id": 31, "type": "private"},
                                         "from": {"first_name": "Asha"}}})
    assert "Welcome, Asha" in sent[0][1] and "/connect?c=" in sent[1][2][0][0]["url"]
    uid = db.upsert_user("a@x.com", "e", "1")
    db.consume_connect_code(db.create_connect_code(31, "A"), uid)
    db.delete_user(uid)
    assert db.count_signups() == 0
