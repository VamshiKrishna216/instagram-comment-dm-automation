import logging
import time

from cryptography.fernet import InvalidToken

from services.config_manager import matches
from services.instagram import MetaError

logger = logging.getLogger(__name__)
SEND_SPACING_SECONDS = 6
MAX_ATTEMPTS = 5


def finish(con, job, status, detail=None, message_id=None, delay=0):
    con.execute("""
        UPDATE instaflow.events
        SET status=%s, detail=%s, message_id=%s, updated_at=now(),
            available_at=now() + %s * interval '1 second',
            comment_text=CASE WHEN %s = 'queued' THEN comment_text ELSE NULL END
        WHERE account_id=%s AND comment_id=%s
    """, (status, detail, message_id, delay, status, job["account_id"], job["comment_id"]))


def claim(db):
    with db.transaction() as con:
        con.execute("SELECT pg_advisory_xact_lock(61709102)")
        job = con.execute("""
            SELECT e.*, a.token, a.status AS account_status, a.expires_at, c.keywords,
                   c.message, c.link, c.disclosure, c.active, c.updated_at AS campaign_updated,
                   now() AS claimed_at
            FROM instaflow.events e
            JOIN instaflow.accounts a ON a.id=e.account_id
            LEFT JOIN instaflow.campaigns c ON c.account_id=e.account_id AND c.media_id=e.media_id
            WHERE e.status='queued' AND e.available_at <= now() AND a.next_send_at <= now()
            AND NOT EXISTS (SELECT 1 FROM instaflow.events sending
                            WHERE sending.account_id=e.account_id AND sending.status='sending')
            ORDER BY e.available_at, e.received_at
            LIMIT 1
            FOR UPDATE OF e, a SKIP LOCKED
        """).fetchone()
        if not job:
            return False, None
        if (job["claimed_at"] - job["occurred_at"]).total_seconds() >= 7 * 86400:
            finish(con, job, "skipped", "reply_window_expired")
        elif job["account_status"] != "connected" or job["expires_at"] <= job["claimed_at"]:
            finish(con, job, "skipped", "account_unavailable")
        elif (not job["active"] or (
                job["attempts"] == 0 and job["occurred_at"] < job["campaign_updated"]
                and job["received_at"] < job["campaign_updated"]
        ) or not matches(job["comment_text"], job["keywords"])):
            finish(con, job, "skipped", "no_campaign_match")
        else:
            con.execute("""
                UPDATE instaflow.accounts SET next_send_at=now() + %s * interval '1 second'
                WHERE id=%s
            """, (SEND_SPACING_SECONDS, job["account_id"]))
            con.execute("""
                UPDATE instaflow.events SET status='sending', attempts=attempts+1, updated_at=now()
                WHERE account_id=%s AND comment_id=%s
            """, (job["account_id"], job["comment_id"]))
            job["attempts"] += 1
            return True, job
        return True, None


def process_one(state):
    worked, job = claim(state.db)
    if not job:
        return worked
    status, detail, message_id, delay = "sent", None, None, 0
    try:
        token = state.settings.vault.decrypt(bytes(job["token"])).decode()
        message = "\n\n".join((job["message"], job["disclosure"], job["link"]))
        message_id = state.instagram.send_dm(job["account_id"], token, job["comment_id"], message)
    except InvalidToken:
        status, detail = "failed", "token_unreadable"
    except MetaError as error:
        status, detail = "failed", error.result
        if error.result == "uncertain":
            status = "uncertain"
        elif error.result in {"throttled", "not_connected"}:
            delay = max(error.retry_after, 30 * 2 ** (job["attempts"] - 1))
            if job["attempts"] < MAX_ATTEMPTS:
                status = "queued"
        if error.code == 190:
            detail = "reconnect_required"

    with state.db.transaction() as con:
        if detail == "throttled":
            con.execute("""
                UPDATE instaflow.accounts SET next_send_at=GREATEST(
                    next_send_at, now() + %s * interval '1 second') WHERE id=%s
            """, (delay, job["account_id"]))
        if detail in {"reconnect_required", "token_unreadable"}:
            con.execute("""
                UPDATE instaflow.accounts SET status='reconnect_required'
                WHERE id=%s AND token=%s
            """, (job["account_id"], job["token"]))
        finish(con, job, status, detail, message_id, delay)
    return worked


def maintain(state):
    with state.db.transaction() as con:
        if not con.execute("SELECT pg_try_advisory_xact_lock(61709103) AS acquired").fetchone()["acquired"]:
            return
        con.execute("DELETE FROM instaflow.sessions WHERE expires_at <= now()")
        con.execute("DELETE FROM instaflow.oauth_states WHERE expires_at <= now()")
        con.execute("DELETE FROM instaflow.login_limit WHERE slot < extract(epoch FROM now()) / 300 - 2")
        con.execute("""
            UPDATE instaflow.events SET status='uncertain', detail='interrupted_send',
                comment_text=NULL, updated_at=now()
            WHERE status='sending' AND updated_at < now() - interval '5 minutes'
        """)
        con.execute("""
            DELETE FROM instaflow.events WHERE received_at < now() - interval '90 days'
            AND status NOT IN ('queued','sending')
        """)
        con.execute("""
            UPDATE instaflow.accounts SET status='reconnect_required'
            WHERE status='connected' AND expires_at <= now()
        """)
        accounts = con.execute("""
            SELECT id, token FROM instaflow.accounts
            WHERE status='connected' AND refresh_at <= now() AND expires_at > now()
            ORDER BY refresh_at LIMIT 5
        """).fetchall()
        for account in accounts:
            con.execute("""
                UPDATE instaflow.accounts SET refresh_at=now() + interval '1 hour'
                WHERE id=%s AND token=%s
            """, (account["id"], account["token"]))

    for account in accounts:
        try:
            token = state.settings.vault.decrypt(bytes(account["token"])).decode()
            refreshed, lifetime = state.instagram.refresh(token)
            save_refreshed(state, account, refreshed, lifetime)
        except (InvalidToken, MetaError) as error:
            if isinstance(error, InvalidToken) or error.code == 190:
                with state.db.transaction() as con:
                    con.execute("""
                        UPDATE instaflow.accounts SET status='reconnect_required'
                        WHERE id=%s AND token=%s AND status='connected'
                    """, (account["id"], account["token"]))


def save_refreshed(state, account, token, lifetime):
    encrypted = state.settings.vault.encrypt(token.encode())
    with state.db.transaction() as con:
        con.execute("""
            UPDATE instaflow.accounts SET token=%s, expires_at=now()+%s * interval '1 second',
                refresh_at=now()+%s * interval '1 second'
            WHERE id=%s AND token=%s AND status='connected'
        """, (encrypted, lifetime, refresh_delay(lifetime), account["id"], account["token"]))


def refresh_delay(lifetime):
    # Meta only refreshes unexpired tokens at least 24 hours old.
    return max(86400, lifetime - 10 * 86400)


def run(state, stop):
    next_maintenance = 0
    while not stop.is_set():
        state.wake.clear()
        try:
            if time.monotonic() >= next_maintenance:
                maintain(state)
                next_maintenance = time.monotonic() + 300
            if process_one(state):
                continue
        except Exception:
            # External errors and database diagnostics can carry credentials or payload data.
            logger.error("Worker operation failed")
        state.wake.wait(15)
