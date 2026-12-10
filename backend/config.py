import hashlib
import hmac
import os
import re
from urllib.parse import urlsplit

from services.vault import TokenVault
from dotenv import load_dotenv

class Settings:
    def __init__(self, bindings=None):
        if bindings is None:
            load_dotenv()
        def get(name):
            return os.environ.get(name) if bindings is None else getattr(bindings, name, None)

        def required(name):
            value = get(name)
            if not value:
                raise RuntimeError(f"Set {name}")
            return value

        self.local = bindings is None and get("LOCAL_DEVELOPMENT") == "1"
        self.database_url = required("DATABASE_URL") if bindings is None else None
        self.public_url = required("PUBLIC_BASE_URL").rstrip("/")
        self.dashboard = (get("DASHBOARD_ORIGIN") or self.public_url).rstrip("/")
        for origin in {self.public_url, self.dashboard}:
            parsed = urlsplit(origin)
            if (not parsed.hostname or parsed.username or parsed.password or parsed.path
                    or parsed.query or parsed.fragment
                    or (parsed.scheme != "https" and not (
                        self.local and parsed.scheme == "http"
                        and parsed.hostname in {"localhost", "127.0.0.1"}
                    ))):
                raise RuntimeError("Configure valid HTTPS origins")

        self.admin_hash = required("ADMIN_PASSWORD_HASH")
        pattern = r"[a-f0-9]{32}:[a-f0-9]{128}" if bindings is None else r"sha256:[a-f0-9]{64}"
        if not re.fullmatch(pattern, self.admin_hash):
            raise RuntimeError("Generate ADMIN_PASSWORD_HASH using hash_password.py")

        self.login_config_id = get("META_LOGIN_CONFIG_ID")
        self.app_id = get("META_APP_ID") if self.login_config_id else get("INSTAGRAM_APP_ID")
        if self.app_id and (not self.app_id.isascii() or not self.app_id.isdecimal()):
            raise RuntimeError("Configure the numeric Instagram App ID")
        self.app_secret = get("META_APP_SECRET") if self.login_config_id else get("INSTAGRAM_APP_SECRET")
        self.webhook_secret = get("META_WEBHOOK_APP_SECRET") or (self.app_secret if self.login_config_id else None)
        self.verify_token = get("WEBHOOK_VERIFY_TOKEN")
        self.meta_ready = all((self.app_id, self.app_secret, self.webhook_secret, self.verify_token))
        self.graph_version = required("GRAPH_API_VERSION")
        if not re.fullmatch(r"v[0-9]+\.[0-9]+", self.graph_version):
            raise RuntimeError("Configure a supported Meta Graph API version")
        self.vault = TokenVault(required("TOKEN_KEYS"), worker=bindings is not None)
        self.redirect_uri = self.public_url + "/oauth/instagram/callback"
        self.cookie = "instaflow" if self.local else "__Host-instaflow"

    def verify_password(self, password):
        salt, expected = self.admin_hash.split(":")
        if salt == "sha256":
            # The Workers verifier is only for a randomly generated 256-bit password.
            return hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), expected)
        value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt),
                              n=32768, r=8, p=1, maxmem=64 << 20)
        return hmac.compare_digest(value, bytes.fromhex(expected))
