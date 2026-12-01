"""Background monitoring loop. Email content lives only in local variables here."""
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from google.auth.exceptions import RefreshError

from . import classifier, config, crypto, db, gmail, telegram

log = logging.getLogger(__name__)

last_cycle_at = 0.0  # unix time the monitor loop last finished a cycle (used by /healthz)


def process_user(user) -> None:
    uid = user["id"]
    try:
        svc = gmail.service_for(crypto.decrypt(user["refresh_token_enc"]))
        if not user["history_id"]:
            db.set_history(uid, gmail.current_history_id(svc))
            return
        ids, cursor = gmail.new_message_ids(svc, user["history_id"])
    except gmail.HistoryExpired:
        # Gmail dropped our cursor: mail since then cannot be listed. Say so rather than miss it silently.
        db.set_history(uid, gmail.current_history_id(svc))
        _tell(user, "⚠️ I lost track of your inbox for a while, so I may have missed some emails. "
                    "Please check your inbox for recent placement mail. Monitoring continues from now.")
        return
    except RefreshError:
        # Student revoked access (or token expired): stop and tell them.
        db.set_monitoring(uid, False)
        _tell(user, "⚠️ Gmail access was revoked, so monitoring is paused. "
                    "Sign in again on the website to resume.")
        return

    for mid in ids:
        if db.already_processed(uid, mid):
            continue
        try:
            email = gmail.fetch_email(svc, mid)
            result = classifier.classify(email)
            if result.notify:
                telegram.send(user["telegram_chat_id"], telegram.format_message(email, result))
            del email, result  # content is discarded; only the marker below is kept
        except PermissionError:
            return  # the student blocked the bot; they were unlinked, nothing more to do
        except Exception:
            attempts = db.record_failure(uid, mid)
            log.warning("email failed for user %s (attempt %s/%s)", uid, attempts, config.MAX_EMAIL_RETRIES,
                        exc_info=True)
            if attempts < config.MAX_EMAIL_RETRIES:
                return  # keep the cursor and retry this email next cycle
            # Give up on this one email so it cannot block the rest of the inbox, and say so.
            _tell(user, "⚠️ I couldn't read one new email after several tries. "
                        "Please check your inbox for anything about placements.")
        db.clear_failure(uid, mid)
        db.mark_processed(uid, mid)
    db.set_history(uid, cursor)


def _tell(user, text: str) -> None:
    try:
        telegram.send(user["telegram_chat_id"], text, html_mode=False)
    except Exception:
        pass


def _safe(user) -> None:
    try:
        process_user(user)
    except Exception:
        log.exception("processing failed for user %s", user["id"])


def run_forever() -> None:
    last_prune = 0.0
    with ThreadPoolExecutor(max_workers=8) as pool:
        while True:
            started = time.time()
            try:
                list(pool.map(_safe, db.active_users()))
                global last_cycle_at
                last_cycle_at = time.time()
                if started - last_prune > 86400:
                    db.prune_markers()
                    last_prune = started
            except Exception:
                log.exception("monitor cycle failed")
            time.sleep(max(1, config.POLL_SECONDS - (time.time() - started)))
