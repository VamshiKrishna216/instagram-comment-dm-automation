import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

router = APIRouter(prefix="/webhook")
MAX_BYTES = 1_000_000


def instagram_id(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 32:
        return value
    return None


def comments(payload):
    if payload.get("object") != "instagram":
        return
    for entry in payload.get("entry", []):
        account = instagram_id(entry.get("id"))
        try:
            timestamp = datetime.fromtimestamp(entry["time"], timezone.utc)
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            continue
        if timestamp > datetime.now(timezone.utc) + timedelta(minutes=1):
            continue
        for change in entry.get("changes", [entry]):
            if change.get("field") != "comments":
                continue
            value = change.get("value", {})
            if not isinstance(value, dict):
                continue
            comment = instagram_id(value.get("id"))
            media = instagram_id(value.get("media", {}).get("id"))
            author = instagram_id(value.get("from", {}).get("id"))
            text = value.get("text")
            if account and comment and media and author and author != account and isinstance(text, str):
                yield account, comment, media, text[:2200], timestamp


async def enqueue(db, items):
    async with db.transaction() as con:
        await con.executemany("""
                INSERT INTO instaflow.events (account_id, comment_id, media_id, comment_text, occurred_at)
                SELECT id, %s, %s, %s, %s FROM instaflow.accounts
                WHERE id = %s AND status = 'connected'
                ON CONFLICT DO NOTHING
            """, [(comment, media, text, stamp, account) for account, comment, media, text, stamp in items])


@router.get("", response_class=PlainTextResponse)
async def verify_webhook(request: Request):
    config = request.state.runtime.settings
    if not config.verify_token:
        raise HTTPException(503, "Instagram webhook configuration is pending")
    query = request.query_params
    token = query.get("hub.verify_token", "").encode()
    challenge = query.get("hub.challenge", "")
    if (query.get("hub.mode") == "subscribe" and challenge
            and hmac.compare_digest(token, config.verify_token.encode())):
        return challenge
    raise HTTPException(403, "Verification failed")


@router.post("")
async def handle_webhook(request: Request):
    state = request.state.runtime
    if not state.settings.webhook_secret:
        raise HTTPException(503, "Instagram webhook configuration is pending")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Payload too large")
        body.extend(chunk)
    signature = "sha256=" + hmac.new(state.settings.webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(request.headers.get("x-hub-signature-256", "").encode(), signature.encode()):
        raise HTTPException(403, "Invalid signature")
    try:
        payload = json.loads(body)
        envelopes = payload if isinstance(payload, list) else [payload]
        items = [item for envelope in envelopes for item in comments(envelope)]
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(400, "Invalid event") from None
    if items:
        await enqueue(state.db, items)
        state.wake.set()
    return {"status": "ok"}
