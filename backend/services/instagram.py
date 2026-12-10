import asyncio
import json
import secrets
from urllib.parse import urlencode

GRAPH = "https://graph.instagram.com"
SCOPES = "instagram_business_basic,instagram_business_manage_comments"
THROTTLED = {4, 17, 32, 613, 80002}


class MetaError(Exception):
    def __init__(self, result, code=None, retry_after=0):
        super().__init__(result)
        self.result = result
        self.code = code
        self.retry_after = retry_after


class Instagram:
    def __init__(self, settings, http_fetch=None):
        self.settings = settings
        self.unified = bool(settings.login_config_id)
        host = "https://graph.facebook.com" if self.unified else GRAPH
        self.api = f"{host}/{settings.graph_version}"
        self.http_fetch = http_fetch

    async def request(self, method, url, *, token=None, params=None, files=None, json_body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if params:
            url += "?" + urlencode(params)
        body = None
        if files:
            boundary = secrets.token_hex(16)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
                     for key, (_, value) in files.items()]
            body = "".join(parts) + f"--{boundary}--\r\n"
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(json_body)
        try:
            async with asyncio.timeout(12):
                if self.http_fetch is not None:
                    options = {"method": method, "headers": headers, "redirect": "manual"}
                    if body is not None:
                        options["body"] = body
                    response = await self.http_fetch(url, **options)
                    status = response.status
                    response_headers = response.headers
                    payload = await response.text()
                else:
                    import httpx
                    async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                        response = await client.request(method, url, headers=headers, content=body)
                    status = response.status_code
                    response_headers = response.headers
                    payload = response.text
        except Exception as error:
            # Only a proven connection-establishment timeout can be retried as an unsent request.
            if self.http_fetch is None:
                import httpx
                if isinstance(error, httpx.ConnectTimeout):
                    raise MetaError("not_connected") from None
            raise MetaError("uncertain") from None

        try:
            data = json.loads(payload)
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        error = data.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        if status == 429 or code in THROTTLED:
            delay = response_headers.get("retry-after") or ""
            raise MetaError("throttled", code, int(delay) if delay.isdigit() and len(delay) < 8 else 0)
        if status >= 500 or status == 408:
            raise MetaError("uncertain", code)
        if not 200 <= status < 300 or error:
            raise MetaError("rejected", code)
        return data

    def authorization_url(self, state):
        if self.unified:
            return "https://www.facebook.com/dialog/oauth?" + urlencode({
                "client_id": self.settings.app_id,
                "config_id": self.settings.login_config_id,
                "redirect_uri": self.settings.redirect_uri,
                "response_type": "code",
                "prompt": "login",
                "state": state,
            })
        return "https://www.instagram.com/oauth/authorize?" + urlencode({
            "client_id": self.settings.app_id,
            "redirect_uri": self.settings.redirect_uri,
            "response_type": "code",
            "scope": SCOPES,
            "state": state,
            "enable_fb_login": "false",
            "force_reauth": "true",
        })

    async def connect(self, code):
        if self.unified:
            return await self.connect_unified(code)
        account, name, token, lifetime = await self.connect_instagram(code)
        return [(account, name, token, lifetime, None)]

    async def connect_unified(self, code):
        try:
            grant = await self.request("GET", f"{self.api}/oauth/access_token", params={
                "client_id": self.settings.app_id, "client_secret": self.settings.app_secret,
                "redirect_uri": self.settings.redirect_uri, "code": code,
            })
            token = grant["access_token"]
            profile = await self.request("GET", f"{self.api}/me", token=token,
                                         params={"fields": "client_business_id"})
            business = str(profile["client_business_id"])
            items = {}
            after = None
            seen = set()
            while True:
                params = {"fields": "id,username", "limit": 100}
                if after:
                    params["after"] = after
                page = await self.request("GET", f"{self.api}/me/assigned_instagram_accounts",
                                          token=token, params=params)
                for item in page["data"]:
                    account = str(item["id"])
                    if not account.isascii() or not account.isdecimal():
                        raise ValueError
                    items[account] = item["username"]
                paging = page.get("paging", {})
                if not paging.get("next"):
                    break
                after = paging["cursors"]["after"]
                if not after or after in seen:
                    raise ValueError
                seen.add(after)
            if not items or not business.isascii() or not business.isdecimal():
                raise ValueError
            lifetime = int(grant.get("expires_in") or 0)
            if lifetime < 0:
                raise ValueError
            for account in items:
                response = await self.request("POST", f"{self.api}/{account}/subscribed_apps",
                                              token=token, params={"subscribed_fields": "comments"})
                if response.get("success") is not True:
                    raise MetaError("subscription_failed")
            return [(account, username, token, lifetime, business) for account, username in items.items()]
        except (IndexError, KeyError, ValueError, TypeError):
            raise MetaError("invalid_response") from None

    async def connect_instagram(self, code):
        try:
            credentials = {
                "client_id": self.settings.app_id,
                "client_secret": self.settings.app_secret,
                "redirect_uri": self.settings.redirect_uri,
                "grant_type": "authorization_code",
                "code": code,
            }
            short = await self.request("POST", "https://api.instagram.com/oauth/access_token",
                                 files={key: (None, value) for key, value in credentials.items()})
            if "data" in short:
                short = short["data"][0]
            long = await self.request("GET", f"{GRAPH}/access_token", params={
                "grant_type": "ig_exchange_token",
                "client_secret": self.settings.app_secret,
                "access_token": short["access_token"],
            })
            token = long["access_token"]
            profile = await self.request("GET", f"{self.api}/me", token=token,
                                   params={"fields": "user_id,username"})
            if "data" in profile:
                profile = profile["data"][0]
            account = str(profile["user_id"])
            if not account.isascii() or not account.isdecimal():
                raise ValueError
            subscribed = await self.request("POST", f"{self.api}/{account}/subscribed_apps",
                                      token=token, params={"subscribed_fields": "comments"})
            if subscribed.get("success") is not True:
                raise MetaError("subscription_failed")
            return account, profile["username"], token, int(long["expires_in"])
        except (IndexError, KeyError, ValueError, TypeError):
            raise MetaError("invalid_response") from None

    async def refresh(self, token):
        data = await self.request("GET", f"{GRAPH}/refresh_access_token", params={
            "grant_type": "ig_refresh_token", "access_token": token,
        })
        try:
            return data["access_token"], int(data["expires_in"])
        except (KeyError, ValueError, TypeError):
            raise MetaError("invalid_response") from None

    async def send_dm(self, account, token, comment_id, message):
        data = await self.request("POST", f"{self.api}/{account}/messages", token=token, json_body={
            "recipient": {"comment_id": comment_id},
            "message": {"text": message},
        })
        if not isinstance(data.get("message_id"), str) or not data["message_id"]:
            raise MetaError("uncertain")
        return data["message_id"]

    async def reels(self, account, token, after=None):
        params = {"fields": "id,media_product_type,caption,permalink", "limit": 50}
        if after:
            params["after"] = after
        data = await self.request("GET", f"{self.api}/{account}/media", token=token, params=params)
        paging = data.get("paging", {})
        return {
            "items": [item for item in data.get("data", []) if item.get("media_product_type") == "REELS"],
            "after": paging.get("cursors", {}).get("after") if paging.get("next") else None,
        }

    async def verify_reel(self, account, token, media_id):
        media = await self.request("GET", f"{self.api}/{media_id}", token=token,
                             params={"fields": "id,owner,media_product_type"})
        return str((media.get("owner") or {}).get("id")) == account and media.get("media_product_type") == "REELS"
