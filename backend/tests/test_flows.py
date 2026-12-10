import hashlib
import hmac
import json
import os
import time
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg.rows import dict_row
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from config import Settings
from main import create_app
from services.instagram import MetaError
from services.worker import maintain, process_one


@pytest.fixture
def site(monkeypatch):
    dsn = os.environ["INSTAFLOW_TEST_DSN"]
    # Use a disposable PostgreSQL database. The fixture clears the application's schema.
    with psycopg.connect(dsn) as con:
        con.execute("DROP SCHEMA IF EXISTS instaflow CASCADE")
    salt = bytes(range(16))
    key = hashlib.scrypt(b"local integration password", salt=salt, n=32768, r=8, p=1, maxmem=64 << 20)
    for name, value in {
        "DATABASE_URL": dsn, "PUBLIC_BASE_URL": "https://testserver",
        "DASHBOARD_ORIGIN": "https://testserver", "LOCAL_DEVELOPMENT": "0",
        "ADMIN_PASSWORD_HASH": f"{salt.hex()}:{key.hex()}",
        "INSTAGRAM_APP_ID": "123", "INSTAGRAM_APP_SECRET": "local-oauth-fixture",
        "META_WEBHOOK_APP_SECRET": "local-webhook-fixture", "WEBHOOK_VERIFY_TOKEN": "local-verify-fixture",
        "TOKEN_KEYS": Fernet.generate_key().decode(), "GRAPH_API_VERSION": "v27.0",
    }.items():
        monkeypatch.setenv(name, value)
    app = create_app(Settings(), start_worker=False)
    with TestClient(app, base_url="https://testserver",
                    headers={"Origin": "https://testserver", "X-InstaFlow": "1"}) as client:
        yield client, app.state.runtime


def login(client):
    response = client.post("/api/login", json={"password": "local integration password"})
    assert response.status_code == 204
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "Secure" in response.headers["set-cookie"]


def connect(client, state, monkeypatch, account="900"):
    meta_calls = []

    async def request(method, url, **kwargs):
        meta_calls.append((method, url))
        if url.endswith("/oauth/access_token"):
            assert kwargs["files"]["code"] == (None, "mock-code")
            return {"data": [{"access_token": "short-fixture"}]}
        if url.endswith("/access_token"):
            assert kwargs["params"]["access_token"] == "short-fixture"
            return {"access_token": f"long-fixture-{account}", "expires_in": 5_184_000}
        if url.endswith("/me"):
            return {"data": [{"user_id": account, "username": f"test_{account}"}]}
        assert url.endswith(f"/{account}/subscribed_apps")
        assert kwargs["params"]["subscribed_fields"] == "comments"
        return {"success": True}

    monkeypatch.setattr(state.instagram, "request", request)
    url = client.post("/api/accounts/connect").json()["url"]
    query = parse_qs(urlsplit(url).query)
    assert query["redirect_uri"] == ["https://testserver/oauth/instagram/callback"]
    callback = "/oauth/instagram/callback"
    assert client.get(callback, params={"state": "wrong", "code": "mock-code"}, follow_redirects=False
                      ).headers["location"].endswith("denied")
    assert not meta_calls
    for outcome in ("connected", "denied"):
        response = client.get(callback, params={"state": query["state"][0], "code": "mock-code"},
                              follow_redirects=False)
        assert response.headers["location"].endswith(outcome)
    assert len(meta_calls) == 4


def campaign(client, state, monkeypatch, account="900"):
    async def verify_reel(owner, token, media):
        return (owner, media) == (account, "501")

    monkeypatch.setattr(state.instagram, "verify_reel", verify_reel)
    response = client.put(f"/api/accounts/{account}/campaigns/501", json={
        "name": "Guide", "keywords": ["GUIDE"], "message": "Here is the guide.",
        "link": "https://example.com/affiliate", "disclosure": "I may earn a commission.",
        "active": True,
    })
    assert response.status_code == 204
    return response


def event(client, state, *, account="900", comment="200", media="501", text="\uff27\uff55\uff49\uff44\uff45 please",
          signed=True, age=0, author="700"):
    body = json.dumps({"object": "instagram", "entry": [{
        "id": account, "time": int(time.time()) - age, "changes": [{
            "field": "comments", "value": {"id": comment, "text": text, "from": {"id": author},
                                           "media": {"id": media}}
        }]
    }]}).encode()
    signature = hmac.new(state.settings.webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhook", content=body, headers={
        "X-Hub-Signature-256": "sha256=" + (signature if signed else "invalid"),
    })


def statuses(client):
    return {row["comment_id"]: row["status"] for row in client.get("/api/dashboard").json()["recent"]}


def test_admin_oauth_and_encryption(site, monkeypatch):
    client, state = site
    assert client.get("/health").json() == {"status": "healthy"}
    assert client.get("/api/dashboard").status_code == 401
    bad = client.post("/api/login", json={"password": "local integration password"}, headers={"Origin": "https://other.example"})
    assert bad.status_code == 403
    login(client)
    connect(client, state, monkeypatch)
    connect(client, state, monkeypatch, "901")
    with psycopg.connect(os.environ["INSTAFLOW_TEST_DSN"], row_factory=dict_row) as con:
        tokens = con.execute("SELECT id, token FROM instaflow.accounts ORDER BY id").fetchall()
    for row in tokens:
        assert b"long-fixture" not in row["token"]
        assert client.portal.call(state.settings.vault.decrypt, row["token"]) == f"long-fixture-{row['id']}".encode()
    assert "token" not in client.get("/api/dashboard").json()["accounts"][0]
    assert client.post("/api/logout").status_code == 204
    assert client.get("/api/dashboard").status_code == 401


def test_webhook_verification_scoping_and_deduplication(site, monkeypatch):
    client, state = site
    params = {"hub.mode": "subscribe", "hub.verify_token": "local-verify-fixture", "hub.challenge": "00042"}
    assert client.get("/webhook", params=params).text == "00042"
    assert client.get("/webhook", params={**params, "hub.verify_token": "wrong"}).status_code == 403
    login(client)
    connect(client, state, monkeypatch)
    connect(client, state, monkeypatch, "901")
    campaign(client, state, monkeypatch)
    for options in ({}, {}, {"comment": "201", "text": "guidebook"}, {"comment": "202", "media": "502"},
                    {"comment": "203", "account": "901"}, {"comment": "204", "account": "999"},
                    {"comment": "205", "author": "900"}, {"comment": "206", "age": 8 * 86400}):
        assert event(client, state, **options).status_code == 200
    assert event(client, state, comment="207", signed=False).status_code == 403
    diagnostics = []

    async def send(account, token, comment, message):
        diagnostics.append((account, token, comment, message))
        return "fixture-message-id"

    monkeypatch.setattr(state.instagram, "send_dm", send)
    while client.portal.call(process_one, state):
        with psycopg.connect(os.environ["INSTAFLOW_TEST_DSN"], row_factory=dict_row) as con:
            con.execute("UPDATE instaflow.accounts SET next_send_at=now()")
    assert statuses(client) == {"200": "sent", "201": "skipped", "202": "skipped",
                                "203": "skipped", "206": "skipped"}
    assert diagnostics == [("900", "long-fixture-900", "200",
                            "Here is the guide.\n\nI may earn a commission.\n\nhttps://example.com/affiliate")]
    assert event(client, state).status_code == 200
    assert not client.portal.call(process_one, state)


def test_persisted_rate_limit_and_ambiguous_outcome(site, monkeypatch):
    client, state = site
    login(client)
    connect(client, state, monkeypatch)
    campaign(client, state, monkeypatch)
    assert event(client, state).status_code == 200

    async def throttle(*args):
        raise MetaError("throttled", retry_after=120)

    monkeypatch.setattr(state.instagram, "send_dm", throttle)
    assert client.portal.call(process_one, state)
    assert statuses(client) == {"200": "queued"}
    assert not client.portal.call(process_one, state)
    with psycopg.connect(os.environ["INSTAFLOW_TEST_DSN"], row_factory=dict_row) as con:
        con.execute("UPDATE instaflow.accounts SET next_send_at=now()")
        con.execute("UPDATE instaflow.events SET available_at=now()")

    async def timeout(*args):
        raise MetaError("uncertain")

    monkeypatch.setattr(state.instagram, "send_dm", timeout)
    assert client.portal.call(process_one, state)
    assert statuses(client) == {"200": "uncertain"}
    assert not client.portal.call(process_one, state)
    assert client.get("/api/dashboard").json()["recent"][0]["attempts"] == 2


def test_refresh_and_interrupted_send(site, monkeypatch):
    client, state = site
    login(client)
    connect(client, state, monkeypatch)
    assert event(client, state).status_code == 200
    with psycopg.connect(os.environ["INSTAFLOW_TEST_DSN"], row_factory=dict_row) as con:
        con.execute("UPDATE instaflow.accounts SET refresh_at=now()")
        con.execute("UPDATE instaflow.events SET status='sending', updated_at=now()-interval '6 minutes'")
    async def refresh(token):
        return "refreshed-fixture", 5_184_000

    monkeypatch.setattr(state.instagram, "refresh", refresh)
    client.portal.call(maintain, state)
    with psycopg.connect(os.environ["INSTAFLOW_TEST_DSN"], row_factory=dict_row) as con:
        row = con.execute("SELECT token, refresh_at > now()+interval '45 days' AS later FROM instaflow.accounts").fetchone()
    assert client.portal.call(state.settings.vault.decrypt, row["token"]) == b"refreshed-fixture"
    assert row["later"]
    assert statuses(client) == {"200": "uncertain"}

def test_unified_login_connects_shared_accounts(site, monkeypatch):
    client, state = site
    from services.instagram import Instagram

    state.settings.login_config_id = "12345"
    state.instagram = Instagram(state.settings)

    async def meta(method, url, **kwargs):
        assert url.startswith("https://graph.facebook.com/")
        if url.endswith("/oauth/access_token"):
            assert kwargs["params"]["code"] == "unified-code"
            return {"access_token": "mock-unified-token"}
        if url.endswith("/me"):
            return {"client_business_id": "1234"}
        if url.endswith("/assigned_instagram_accounts"):
            return {"data": [{"id": "900", "username": "one"}, {"id": "901", "username": "two"}]}
        assert method == "POST"
        assert url.endswith(("/900/subscribed_apps", "/901/subscribed_apps"))
        return {"success": True}

    monkeypatch.setattr(state.instagram, "request", meta)
    login(client)
    url = client.post("/api/accounts/connect").json()["url"]
    assert urlsplit(url).hostname == "www.facebook.com"
    query = parse_qs(urlsplit(url).query)
    assert query["config_id"] == ["12345"]
    result = client.get("/oauth/instagram/callback", params={
        "code": "unified-code", "state": query["state"][0],
    }, follow_redirects=False)
    assert result.headers["location"].endswith("connected")
    accounts = client.get("/api/dashboard").json()["accounts"]
    assert [(item["id"], item["expires_at"]) for item in accounts] == [("900", None), ("901", None)]
