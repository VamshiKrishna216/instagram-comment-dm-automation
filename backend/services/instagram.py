from urllib.parse import urlencode

import requests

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
    def __init__(self, settings):
        self.settings = settings
        self.api = f"{GRAPH}/{settings.graph_version}"

    def request(self, method, url, *, token=None, **kwargs):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            with requests.request(method, url, headers=headers, timeout=(4, 8),
                                  allow_redirects=False, **kwargs) as response:
                try:
                    data = response.json()
                except ValueError:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                error = data.get("error")
                code = error.get("code") if isinstance(error, dict) else None
                if response.status_code == 429 or code in THROTTLED:
                    delay = response.headers.get("Retry-After", "")
                    raise MetaError("throttled", code, int(delay) if delay.isdigit() and len(delay) < 8 else 0)
                if response.status_code >= 500 or response.status_code == 408:
                    raise MetaError("uncertain", code)
                if not response.ok or error or response.is_redirect:
                    raise MetaError("rejected", code)
                return data
        except requests.ConnectTimeout:
            raise MetaError("not_connected") from None
        except requests.RequestException:
            raise MetaError("uncertain") from None

    def authorization_url(self, state):
        return "https://www.instagram.com/oauth/authorize?" + urlencode({
            "client_id": self.settings.app_id,
            "redirect_uri": self.settings.redirect_uri,
            "response_type": "code",
            "scope": SCOPES,
            "state": state,
            "enable_fb_login": "false",
            "force_reauth": "true",
        })

    def connect(self, code):
        try:
            credentials = {
                "client_id": self.settings.app_id,
                "client_secret": self.settings.app_secret,
                "redirect_uri": self.settings.redirect_uri,
                "grant_type": "authorization_code",
                "code": code,
            }
            short = self.request("POST", "https://api.instagram.com/oauth/access_token",
                                 files={key: (None, value) for key, value in credentials.items()})
            if "data" in short:
                short = short["data"][0]
            long = self.request("GET", f"{GRAPH}/access_token", params={
                "grant_type": "ig_exchange_token",
                "client_secret": self.settings.app_secret,
                "access_token": short["access_token"],
            })
            token = long["access_token"]
            profile = self.request("GET", f"{self.api}/me", token=token,
                                   params={"fields": "user_id,username"})
            if "data" in profile:
                profile = profile["data"][0]
            account = str(profile["user_id"])
            if not account.isascii() or not account.isdecimal():
                raise ValueError
            subscribed = self.request("POST", f"{self.api}/{account}/subscribed_apps",
                                      token=token, params={"subscribed_fields": "comments"})
            if subscribed.get("success") is not True:
                raise MetaError("subscription_failed")
            return account, profile["username"], token, int(long["expires_in"])
        except (IndexError, KeyError, ValueError, TypeError):
            raise MetaError("invalid_response") from None

    def refresh(self, token):
        data = self.request("GET", f"{GRAPH}/refresh_access_token", params={
            "grant_type": "ig_refresh_token", "access_token": token,
        })
        try:
            return data["access_token"], int(data["expires_in"])
        except (KeyError, ValueError, TypeError):
            raise MetaError("invalid_response") from None

    def send_dm(self, account, token, comment_id, message):
        data = self.request("POST", f"{self.api}/{account}/messages", token=token, json={
            "recipient": {"comment_id": comment_id},
            "message": {"text": message},
        })
        if not isinstance(data.get("message_id"), str) or not data["message_id"]:
            raise MetaError("uncertain")
        return data["message_id"]

    def reels(self, account, token, after=None):
        params = {"fields": "id,media_product_type,caption,permalink", "limit": 50}
        if after:
            params["after"] = after
        data = self.request("GET", f"{self.api}/{account}/media", token=token, params=params)
        paging = data.get("paging", {})
        return {
            "items": [item for item in data.get("data", []) if item.get("media_product_type") == "REELS"],
            "after": paging.get("cursors", {}).get("after") if paging.get("next") else None,
        }

    def verify_reel(self, account, token, media_id):
        media = self.request("GET", f"{self.api}/{media_id}", token=token,
                             params={"fields": "id,owner,media_product_type"})
        return str((media.get("owner") or {}).get("id")) == account and media.get("media_product_type") == "REELS"
