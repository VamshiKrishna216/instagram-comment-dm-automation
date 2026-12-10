import asyncio
import logging
import time

from services.config_manager import matches
from services.instagram import MetaError
from services.vault import InvalidToken

logger = logging.getLogger(__name__)
SEND_SPACING_SECONDS = 6
MAX_ATTEMPTS = 5


async def finish(con, job, status, detail=None, message_id=None, delay=0):
    await con.execute("""
        UPDATE instaflow.events
        SET status=%s, detail=%s, message_id=%s, updated_at=now(),
            available_at=now() + %s * interval '1 second',
            comment_text=CASE WHEN %s = 'queued' THEN comment_text ELSE NULL END
        WHERE account_id=%s AND comment_id=%s
    """, (status, detail, message_id, delay, status, job["account_id"], job["comment_id"]))


async def claim(db):
    async with db.transaction() as con:
        await con.execute("SELECT pg_advisory_xact_lock(61709102)")
        job = await con.one("""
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
        """)
        if not job:
            return False, None
        if (job["claimed_at"] - job["occurred_at"]).total_seconds() >= 7 * 86400:
            await finish(con, job, "skipped", "reply_window_expired")
        elif job["account_status"] != "connected" or job["expires_at"] <= job["claimed_at"]:
            await finish(con, job, "skipped", "account_unavailable")
        elif (not job["active"] or (
                job["attempts"] == 0 and job["occurred_at"] < job["campaign_updated"]
                and job["received_at"] < job["campaign_updated"]
        ) or not matches(job["comment_text"], job["keywords"])):
            await finish(con, job, "skipped", "no_campaign_match")
        else:
            await con.execute("""
                UPDATE instaflow.accounts SET next_send_at=now() + %s * interval '1 second'
                WHERE id=%s
            """, (SEND_SPACING_SECONDS, job["account_id"]))
            await con.execute("""
                UPDATE instaflow.events SET status='sending', attempts=attempts+1, updated_at=now()
                WHERE account_id=%s AND comment_id=%s
            """, (job["account_id"], job["comment_id"]))
            job["attempts"] += 1
            return True, job
        return True, None


async def process_one(state):
    worked, job = await claim(state.db)
    if not job:
        return worked
    status, detail, message_id, delay = "sent", None, None, 0
    try:
        token = (await state.settings.vault.decrypt(bytes(job["token"]))).decode()
        message = "\n\n".join((job["message"], job["disclosure"], job["link"]))
        message_id = await state.instagram.send_dm(job["account_id"], token, job["comment_id"], message)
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

    async with state.db.transaction() as con:
        if detail == "throttled":
            await con.execute("""
                UPDATE instaflow.accounts SET next_send_at=GREATEST(
                    next_send_at, now() + %s * interval '1 second') WHERE id=%s
            """, (delay, job["account_id"]))
        if detail in {"reconnect_required", "token_unreadable"}:
            await con.execute("""
                UPDATE instaflow.accounts SET status='reconnect_required'
                WHERE id=%s AND token=%s
            """, (job["account_id"], job["token"]))
        await finish(con, job, status, detail, message_id, delay)
    return worked


async def maintain(state):
    async with state.db.transaction() as con:
        if not (await con.one("SELECT pg_try_advisory_xact_lock(61709103) AS acquired"))["acquired"]:
            return
        await con.execute("DELETE FROM instaflow.sessions WHERE expires_at <= now()")
        await con.execute("DELETE FROM instaflow.oauth_states WHERE expires_at <= now()")
        await con.execute("DELETE FROM instaflow.login_limit WHERE slot < extract(epoch FROM now()) / 300 - 2")
        await con.execute("""
            UPDATE instaflow.events SET status='uncertain', detail='interrupted_send',
                comment_text=NULL, updated_at=now()
            WHERE status='sending' AND updated_at < now() - interval '5 minutes'
        """)
        await con.execute("""
            DELETE FROM instaflow.events WHERE received_at < now() - interval '90 days'
            AND status NOT IN ('queued','sending')
        """)
        await con.execute("""
            UPDATE instaflow.accounts SET status='reconnect_required'
            WHERE status='connected' AND expires_at <= now()
        """)
        accounts = await con.all("""
            SELECT id, token FROM instaflow.accounts
            WHERE status='connected' AND refresh_at <= now() AND expires_at > now()
            ORDER BY refresh_at LIMIT 5
        """)
        for account in accounts:
            await con.execute("""
                UPDATE instaflow.accounts SET refresh_at=now() + interval '1 hour'
                WHERE id=%s AND token=%s
            """, (account["id"], account["token"]))

    for account in accounts:
        try:
            token = (await state.settings.vault.decrypt(bytes(account["token"]))).decode()
            refreshed, lifetime = await state.instagram.refresh(token)
            await save_refreshed(state, account, refreshed, lifetime)
        except (InvalidToken, MetaError) as error:
            if isinstance(error, InvalidToken) or error.code == 190:
                async with state.db.transaction() as con:
                    await con.execute("""
                        UPDATE instaflow.accounts SET status='reconnect_required'
                        WHERE id=%s AND token=%s AND status='connected'
                    """, (account["id"], account["token"]))


async def save_refreshed(state, account, token, lifetime):
    encrypted = await state.settings.vault.encrypt(token.encode())
    async with state.db.transaction() as con:
        await con.execute("""
            UPDATE instaflow.accounts SET token=%s, expires_at=now()+%s * interval '1 second',
                refresh_at=now()+%s * interval '1 second'
            WHERE id=%s AND token=%s AND status='connected'
        """, (encrypted, lifetime, refresh_delay(lifetime), account["id"], account["token"]))


def refresh_delay(lifetime):
    # Meta only refreshes unexpired tokens at least 24 hours old.
    return max(86400, lifetime - 10 * 86400)


async def run(state):
    next_maintenance = 0
    while True:
        state.wake.clear()
        try:
            if time.monotonic() >= next_maintenance:
                await maintain(state)
                next_maintenance = time.monotonic() + 300
            if await process_one(state):
                continue
        except Exception:
            logger.error("Worker operation failed")
        try:
            await asyncio.wait_for(state.wake.wait(), timeout=15)
        except TimeoutError:
            pass
