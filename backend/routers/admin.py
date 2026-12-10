import hashlib
import hmac
import re
import secrets
import time
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator

from services.config_manager import normalize
from services.instagram import MetaError
from services.worker import refresh_delay

router = APIRouter()
InstagramID = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,32}$")]


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def check_origin(request):
    settings = request.state.runtime.settings
    if request.headers.get("origin") not in {settings.dashboard, settings.public_url}:
        raise HTTPException(403, "Invalid dashboard origin")
    if request.headers.get("x-instaflow") != "1":
        raise HTTPException(403, "Missing dashboard request header")


async def require_session(request: Request):
    state = request.state.runtime
    session = digest(request.cookies.get(state.settings.cookie, ""))
    async with state.db.transaction() as con:
        active = await con.one("""
            SELECT 1 FROM instaflow.sessions WHERE id=%s AND expires_at>now()
        """, (session,))
    if not active:
        raise HTTPException(401, "Sign in required")
    if request.method not in {"GET", "HEAD"}:
        check_origin(request)
    return session


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=512)


@router.post("/api/login", status_code=204)
async def login(request: Request, response: Response, credentials: Login):
    check_origin(request)
    state = request.state.runtime
    settings = state.settings
    slot = int(time.time()) // 300
    async with state.db.transaction() as con:
        limit = await con.one("""
            INSERT INTO instaflow.login_limit VALUES (%s, 1)
            ON CONFLICT (slot) DO UPDATE SET attempts=instaflow.login_limit.attempts+1
            WHERE instaflow.login_limit.attempts < 8 RETURNING attempts
        """, (slot,))
    if not limit:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
    if not settings.verify_password(credentials.password):
        raise HTTPException(401, "Invalid password")
    session = secrets.token_urlsafe(32)
    async with state.db.transaction() as con:
        await con.execute("DELETE FROM instaflow.sessions WHERE id=%s",
                    (digest(request.cookies.get(settings.cookie, "")),))
        await con.execute("INSERT INTO instaflow.sessions VALUES (%s, now()+interval '8 hours')", (digest(session),))
    response.set_cookie(settings.cookie, session, max_age=28800, httponly=True,
                        secure=not settings.local, samesite="lax")


@router.post("/api/logout", status_code=204)
async def logout(request: Request, response: Response, session=Depends(require_session)):
    state = request.state.runtime
    async with state.db.transaction() as con:
        await con.execute("DELETE FROM instaflow.sessions WHERE id=%s", (session,))
    response.delete_cookie(state.settings.cookie, secure=not state.settings.local, httponly=True, samesite="lax")


@router.post("/api/accounts/connect")
async def connect(request: Request, session=Depends(require_session)):
    state = request.state.runtime
    if not state.settings.meta_ready:
        raise HTTPException(503, "Instagram app configuration is pending")
    value = secrets.token_urlsafe(32)
    async with state.db.transaction() as con:
        await con.execute("INSERT INTO instaflow.oauth_states VALUES (%s,%s,now()+interval '10 minutes')",
                    (digest(value), session))
    return {"url": state.instagram.authorization_url(value)}


@router.get("/oauth/instagram/callback")
async def callback(request: Request, code: str = "", state: str = ""):
    app = request.state.runtime
    if not app.settings.meta_ready:
        raise HTTPException(503, "Instagram app configuration is pending")
    session = digest(request.cookies.get(app.settings.cookie, ""))
    async with app.db.transaction() as con:
        valid = await con.one("""
            DELETE FROM instaflow.oauth_states
            WHERE id=%s AND session_id=%s AND expires_at>now()
                AND EXISTS (SELECT 1 FROM instaflow.sessions s WHERE s.id=session_id AND s.expires_at>now())
            RETURNING id
        """, (digest(state), session))
    result = "denied"
    if valid and code:
        try:
            accounts = await app.instagram.connect(code)
            async with app.db.transaction() as con:
                for account, username, token, lifetime, business in accounts:
                    encrypted = await app.settings.vault.encrypt(token.encode())
                    delay = None if business else refresh_delay(lifetime)
                    await con.execute("""
                        INSERT INTO instaflow.accounts
                            (id,username,token,expires_at,refresh_at,status,client_business_id)
                        VALUES (%s,%s,%s,
                            COALESCE(now()+%s*interval '1 second','infinity'),
                            COALESCE(now()+%s*interval '1 second','infinity'),'connected',%s)
                        ON CONFLICT (id) DO UPDATE SET username=excluded.username, token=excluded.token,
                            expires_at=excluded.expires_at, refresh_at=excluded.refresh_at,status='connected',
                            client_business_id=excluded.client_business_id
                    """, (account, username, encrypted, lifetime or None, delay, business))
            result = "connected"
        except MetaError:
            result = "meta_error"
    return RedirectResponse(app.settings.dashboard + "/?instagram=" + result,
                            status_code=303, headers={"Referrer-Policy": "no-referrer"})


@router.post("/api/accounts/{account}/disconnect", status_code=204)
async def disconnect(request: Request, account: InstagramID, _=Depends(require_session)):
    async with request.state.runtime.db.transaction() as con:
        await con.execute("UPDATE instaflow.accounts SET status='disconnected', token=NULL WHERE id=%s", (account,))
        await con.execute("""
            UPDATE instaflow.events SET status='skipped', detail='account_disconnected',
                comment_text=NULL, updated_at=now()
            WHERE account_id=%s AND status='queued'
        """, (account,))


async def account_token(app, account):
    async with app.db.transaction() as con:
        row = await con.one("""
            SELECT token FROM instaflow.accounts
            WHERE id=%s AND status='connected' AND expires_at>now()
        """, (account,))
    if not row:
        raise HTTPException(409, "Connect the account first")
    return (await app.settings.vault.decrypt(bytes(row["token"]))).decode()


@router.get("/api/accounts/{account}/reels")
async def reels(request: Request, account: InstagramID, after: str | None = None, _=Depends(require_session)):
    app = request.state.runtime
    token = await account_token(app, account)
    try:
        return await app.instagram.reels(account, token, after)
    except MetaError:
        raise HTTPException(502, "Instagram could not list reels") from None


class Campaign(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    keywords: list[Annotated[str, StringConstraints(min_length=1, max_length=80)]] = Field(min_length=1, max_length=20)
    message: str = Field(min_length=1, max_length=400)
    link: str = Field(min_length=1, max_length=400)
    disclosure: str = Field(min_length=1, max_length=180)
    active: bool = False

    @field_validator("name", "message", "disclosure")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("A value is required")
        return value.strip()

    @field_validator("keywords")
    @classmethod
    def keyword_list(cls, values):
        values = list(dict.fromkeys(normalize(item) for item in values))
        if not all(re.search(r"\w", item) for item in values):
            raise ValueError("Keywords must include text")
        return values

    @field_validator("link")
    @classmethod
    def https_link(cls, value):
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or any(char.isspace() or ord(char) < 32 for char in value)):
            raise ValueError("Enter an HTTPS affiliate URL")
        return value


@router.put("/api/accounts/{account}/campaigns/{media}", status_code=204)
async def save_campaign(request: Request, account: InstagramID, media: InstagramID,
                  value: Campaign, _=Depends(require_session)):
    app = request.state.runtime
    if value.active:
        token = await account_token(app, account)
        try:
            if not await app.instagram.verify_reel(account, token, media):
                raise HTTPException(422, "Choose a reel owned by this account")
        except MetaError:
            raise HTTPException(502, "Instagram could not verify this reel") from None
    async with app.db.transaction() as con:
        if not await con.one("SELECT 1 FROM instaflow.accounts WHERE id=%s", (account,)):
            raise HTTPException(404, "Unknown account")
        await con.execute("""
            INSERT INTO instaflow.campaigns (account_id, media_id, name, keywords, message, link, disclosure, active)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (account_id,media_id) DO UPDATE SET name=excluded.name,keywords=excluded.keywords,
                message=excluded.message,link=excluded.link,disclosure=excluded.disclosure,
                active=excluded.active,updated_at=now()
        """, (account, media, value.name, value.keywords, value.message, value.link, value.disclosure, value.active))


@router.get("/api/dashboard")
async def dashboard(request: Request, _=Depends(require_session)):
    async with request.state.runtime.db.transaction() as con:
        return {
            "accounts": await con.all("""
                SELECT id,username,CASE WHEN isfinite(expires_at) THEN expires_at END AS expires_at,status FROM instaflow.accounts ORDER BY username
            """),
            "campaigns": await con.all("SELECT * FROM instaflow.campaigns ORDER BY updated_at DESC"),
            "recent": await con.all("""
                SELECT account_id,comment_id,media_id,status,attempts,message_id,detail,received_at
                FROM instaflow.events ORDER BY received_at DESC LIMIT 100
            """),
            "analytics": await con.all("""
                SELECT account_id,status,count(*) AS total FROM instaflow.events
                WHERE received_at >= now()-interval '30 days' GROUP BY account_id,status
            """),
        }
