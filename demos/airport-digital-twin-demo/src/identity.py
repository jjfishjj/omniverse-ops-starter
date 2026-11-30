from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _now(): return datetime.now(timezone.utc)


class IdentityService:
    """Server-side identity and session authority for the PoC.

    local-demo provides real sessions and backend authorization for demonstrations.
    oidc-proxy accepts identity headers only when the bridge is deployed behind a
    trusted OIDC gateway and AIRPORT_IDENTITY_MODE=oidc-proxy is explicitly set.
    """
    def __init__(self, config_path=ROOT / "config" / "identity.json"):
        self.config = json.loads(Path(config_path).read_text())
        self.mode = os.getenv("AIRPORT_IDENTITY_MODE", self.config.get("mode", "local-demo"))
        self.sessions, self._lock = {}, threading.Lock()

    def _role_for_groups(self, groups, policy):
        matches = [key for key, value in policy["roles"].items() if value["group"] in groups]
        return "management" if "management" in matches else (matches[0] if matches else policy["defaultRole"])

    def login(self, username, password, policy):
        if self.mode != "local-demo": raise PermissionError("Password login is disabled in enterprise OIDC mode")
        expected = os.getenv("AIRPORT_DEMO_PASSWORD", "airport-demo")
        if not hmac.compare_digest(str(password), expected): raise PermissionError("Invalid username or password")
        user = next((item for item in self.config["users"] if item["username"] == username), None)
        if not user: raise PermissionError("Invalid username or password")
        return self._new_session({**user, "role": self._role_for_groups(user["groups"], policy), "provider": "local-demo"})

    def _new_session(self, user):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        expires = _now() + timedelta(hours=int(self.config.get("sessionHours", 8)))
        with self._lock: self.sessions[hashlib.sha256(token.encode()).hexdigest()] = {"user": user, "csrf": csrf, "expires": expires}
        return token, csrf, user

    def from_headers(self, headers, policy):
        if self.mode == "oidc-proxy":
            expected_proxy_secret = os.getenv("AIRPORT_OIDC_PROXY_SECRET", "")
            supplied_proxy_secret = headers.get("X-Airport-Proxy-Secret", "")
            if not expected_proxy_secret or not hmac.compare_digest(expected_proxy_secret, supplied_proxy_secret): return None, None
            username = headers.get("X-Forwarded-User", "").strip()
            groups = [item.strip() for item in headers.get("X-Forwarded-Groups", "").split(",") if item.strip()]
            if username: return {"username": username, "displayName": headers.get("X-Forwarded-Name", username), "groups": groups, "role": self._role_for_groups(groups, policy), "provider": "enterprise-oidc"}, None
        cookie = SimpleCookie(); cookie.load(headers.get("Cookie", "")); morsel = cookie.get("airport_session")
        if not morsel: return None, None
        key = hashlib.sha256(morsel.value.encode()).hexdigest()
        with self._lock:
            session = self.sessions.get(key)
            if not session or session["expires"] <= _now(): self.sessions.pop(key, None); return None, None
            return session["user"], session["csrf"]

    def logout(self, headers):
        cookie = SimpleCookie(); cookie.load(headers.get("Cookie", "")); morsel = cookie.get("airport_session")
        if morsel:
            with self._lock: self.sessions.pop(hashlib.sha256(morsel.value.encode()).hexdigest(), None)

    def public_status(self, headers, policy):
        user, csrf = self.from_headers(headers, policy)
        return {"ok": True, "authenticated": bool(user), "mode": self.mode, "user": user, "csrfToken": csrf}

    def readiness(self):
        if self.mode == "local-demo":return {"ok":True,"mode":self.mode,"productionReady":False,"missing":["AIRPORT_IDENTITY_MODE=oidc-proxy","AIRPORT_OIDC_PROXY_SECRET"]}
        missing=[]
        if not os.getenv("AIRPORT_OIDC_PROXY_SECRET"):missing.append("AIRPORT_OIDC_PROXY_SECRET")
        return {"ok":not missing,"mode":self.mode,"productionReady":not missing,"missing":missing}

    def require(self, headers, policy, roles=None, csrf=False):
        user, csrf_token = self.from_headers(headers, policy)
        if not user: raise PermissionError("Authentication required")
        if csrf and self.mode == "oidc-proxy" and headers.get("X-Airport-CSRF-Verified", "").lower() != "true": raise PermissionError("OIDC gateway CSRF verification required")
        if csrf and self.mode != "oidc-proxy" and not hmac.compare_digest(headers.get("X-CSRF-Token", ""), csrf_token or ""): raise PermissionError("Invalid CSRF token")
        if roles and user["role"] not in roles: raise PermissionError(f"Role {user['role']} is not permitted")
        return user
