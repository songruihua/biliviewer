"""Lightweight 30-day HMAC cookie authentication for public BiliViewer deployments."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from http.cookies import SimpleCookie

from storage import Storage

SESSION_COOKIE_NAME = "bv_session"
SESSION_TTL_SECONDS = 30 * 24 * 3600  # 30 days
MAX_FAILED_ATTEMPTS = 5
ATTEMPT_WINDOW_SECONDS = 300
LOCKOUT_SECONDS = 60


class AuthManager:
    """Stateless HMAC-signed session cookie manager with login rate limiting."""

    def __init__(self, storage: Storage, password: str = "") -> None:
        self.storage = storage
        self.password = password.strip()
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._secret = self._load_or_create_secret()

    @property
    def enabled(self) -> bool:
        return bool(self.password)

    def _load_or_create_secret(self) -> str:
        settings = self.storage.get_settings()
        secret = settings.get("auth_secret", "").strip()
        if not secret:
            secret = secrets.token_hex(32)
            self.storage.set_setting("auth_secret", secret)
        return secret

    def _signing_key(self) -> bytes:
        # Include a password digest so changing the password invalidates prior sessions.
        pw_hash = hashlib.sha256(self.password.encode("utf-8")).hexdigest()
        return f"{self._secret}:{pw_hash}".encode("utf-8")

    def create_session_token(self, now: int | None = None) -> str:
        expires_at = (now if now is not None else int(time.time())) + SESSION_TTL_SECONDS
        payload = str(expires_at)
        sig = hmac.new(self._signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: str, now: int | None = None) -> bool:
        if not self.enabled:
            return True
        if not token or "." not in token:
            return False
        payload, sig = token.split(".", 1)
        if not payload.isdigit():
            return False
        expected = hmac.new(self._signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        current = now if now is not None else int(time.time())
        return int(payload) > current

    def extract_token_from_header(self, cookie_header: str) -> str:
        if not cookie_header:
            return ""
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return ""
        morsel = cookie.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else ""

    def is_request_authenticated(self, cookie_header: str) -> bool:
        if not self.enabled:
            return True
        token = self.extract_token_from_header(cookie_header)
        return self.verify_session_token(token)

    def attempt_login(self, candidate: str, client_ip: str) -> tuple[bool, str, int]:
        """Verify password with brute-force throttling. Returns (ok, message, retry_after)."""
        if not self.enabled:
            return True, "", 0

        now = time.time()
        with self._lock:
            locked_until = self._locked_until.get(client_ip, 0.0)
            if now < locked_until:
                wait = max(1, int(locked_until - now))
                return False, f"尝试次数过多，请 {wait} 秒后再试", wait

        if hmac.compare_digest(candidate, self.password):
            with self._lock:
                self._failures.pop(client_ip, None)
                self._locked_until.pop(client_ip, None)
            return True, "", 0

        with self._lock:
            recent = [t for t in self._failures.get(client_ip, []) if now - t < ATTEMPT_WINDOW_SECONDS]
            recent.append(now)
            self._failures[client_ip] = recent
            if len(recent) >= MAX_FAILED_ATTEMPTS:
                self._locked_until[client_ip] = now + LOCKOUT_SECONDS
                self._failures[client_ip] = []
                return False, f"密码连续错误过多，请 {LOCKOUT_SECONDS} 秒后再试", LOCKOUT_SECONDS

        return False, "密码错误", 0

    def build_set_cookie_header(self, token: str, *, secure: bool = False) -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}={token}",
            "Path=/",
            f"Max-Age={SESSION_TTL_SECONDS}",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    def build_clear_cookie_header(self, *, secure: bool = False) -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}=",
            "Path=/",
            "Max-Age=0",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)
