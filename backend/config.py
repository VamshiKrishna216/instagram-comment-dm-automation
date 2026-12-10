import os
import re
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, MultiFernet
from dotenv import load_dotenv

load_dotenv()


class Settings:
    def __init__(self):
        def required(name):
            value = os.environ.get(name)
            if not value:
                raise RuntimeError(f"Set {name}")
            return value

        self.local = os.getenv("LOCAL_DEVELOPMENT") == "1"
        self.database_url = required("DATABASE_URL")
        self.public_url = required("PUBLIC_BASE_URL").rstrip("/")
        self.dashboard = required("DASHBOARD_ORIGIN").rstrip("/")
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
        if not re.fullmatch(r"[a-f0-9]{32}:[a-f0-9]{128}", self.admin_hash):
            raise RuntimeError("Generate ADMIN_PASSWORD_HASH using hash_password.py")

        self.app_id = required("INSTAGRAM_APP_ID")
        if not self.app_id.isascii() or not self.app_id.isdecimal():
            raise RuntimeError("Configure the numeric Instagram App ID")
        self.app_secret = required("INSTAGRAM_APP_SECRET")
        self.webhook_secret = required("META_WEBHOOK_APP_SECRET")
        self.verify_token = required("WEBHOOK_VERIFY_TOKEN")
        self.graph_version = required("GRAPH_API_VERSION")
        if not re.fullmatch(r"v[0-9]+\.[0-9]+", self.graph_version):
            raise RuntimeError("Configure a supported Meta Graph API version")
        self.vault = MultiFernet([Fernet(key.strip().encode()) for key in required("TOKEN_KEYS").split(",")])
        self.redirect_uri = self.public_url + "/oauth/instagram/callback"
        self.cookie = "instaflow" if self.local else "__Host-instaflow"
