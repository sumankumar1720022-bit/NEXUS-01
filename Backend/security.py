"""Security utilities for NEXUS-01.

Provides:
- Safe environment token loading with validation warnings
- Constant-time credential verification across all registered tokens
- Salted PBKDF2-HMAC-SHA256 hashing & verification for the Emergency Kill Code
  (with support for pre-hashed SHA-256 env values via NEXUS_KILL_CODE_HASH)
- Sliding-window in-memory rate limiter for HTTP, WebSocket, and kill-code attempts
- Optional revocation set synced with persistent DB tokens
- Security response header middleware
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional, Tuple

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("nexus.security")

# PBKDF2 parameters for kill-code hashing
_PBKDF2_ITERATIONS = 120_000
_KILL_HASH_PREFIX = "pbkdf2_sha256$"


def hash_secret(plaintext: str, salt: Optional[str] = None) -> str:
    """Hash a secret (kill code or token) with salted PBKDF2-HMAC-SHA256."""
    if not isinstance(plaintext, str) or not plaintext:
        raise ValueError("Secret value must be a non-empty string.")
    salt_hex = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        plaintext.encode("utf-8"),
        salt_hex.encode("utf-8"),
        _PBKDF2_ITERATIONS,
    ).hex()
    return f"{_KILL_HASH_PREFIX}{salt_hex}${digest}"


def verify_secret(plaintext: str, stored_hash: str) -> bool:
    """Verify a plaintext secret against a PBKDF2 hash or legacy SHA-256 hex digest."""
    if (
        not isinstance(plaintext, str)
        or not plaintext
        or not isinstance(stored_hash, str)
        or not stored_hash
    ):
        return False

    if stored_hash.startswith(_KILL_HASH_PREFIX):
        parts = stored_hash.split("$")
        if len(parts) != 3:
            return False
        _, salt_hex, expected_hex = parts
        candidate_hex = hashlib.pbkdf2_hmac(
            "sha256",
            plaintext.encode("utf-8"),
            salt_hex.encode("utf-8"),
            _PBKDF2_ITERATIONS,
        ).hex()
        return hmac.compare_digest(candidate_hex, expected_hex)

    # Support plain SHA-256 hex hash in NEXUS_KILL_CODE_HASH (64 hex chars)
    if len(stored_hash) == 64:
        try:
            int(stored_hash, 16)
        except ValueError:
            return False
        candidate = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
        return hmac.compare_digest(candidate, stored_hash.lower())

    return False


def hash_token_lookup(token: str) -> str:
    """Fast deterministic SHA-256 digest used for storing/looking up high-entropy API tokens."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_secure_token(prefix: str = "nx") -> str:
    """Generate a cryptographically strong random token."""
    return f"{prefix}_{secrets.token_urlsafe(24)}"


def load_env_agent_tokens() -> Dict[str, str]:
    """Load and validate NEXUS_AGENT_TOKENS JSON object from environment."""
    raw = os.getenv("NEXUS_AGENT_TOKENS", "").strip()
    if not raw:
        return {}

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("NEXUS_AGENT_TOKENS contains invalid JSON; ignoring.")
        return {}

    if not isinstance(data, dict):
        logger.warning("NEXUS_AGENT_TOKENS must be a JSON object; ignoring.")
        return {}

    cleaned: Dict[str, str] = {}
    for agent_id, token in data.items():
        clean_id = str(agent_id).strip()
        if clean_id and isinstance(token, str) and token:
            cleaned[clean_id] = token
    return cleaned


def load_admin_token() -> Optional[str]:
    """Load optional NEXUS_ADMIN_TOKEN for human operator/admin actions."""
    token = os.getenv("NEXUS_ADMIN_TOKEN", "").strip()
    return token or None


def constant_time_match_token(
    supplied_token: str,
    tokens: Dict[str, str],
) -> Optional[str]:
    """Check supplied_token against all tokens without early-exit timing leak."""
    if not isinstance(supplied_token, str) or not supplied_token or not tokens:
        return None

    matched_agent: Optional[str] = None
    for agent_id, expected_token in tokens.items():
        if not isinstance(expected_token, str) or not expected_token:
            continue
        if hmac.compare_digest(supplied_token, expected_token):
            if matched_agent is None:
                matched_agent = agent_id
    return matched_agent


def get_configured_kill_code_hash() -> Optional[str]:
    """Return a verifiable hash for the configured kill code, if any.

    Checks NEXUS_KILL_CODE_HASH first, then NEXUS_KILL_CODE (hashed on read).
    Never returns the plaintext kill code.
    """
    prehashed = os.getenv("NEXUS_KILL_CODE_HASH", "").strip()
    if prehashed:
        return prehashed
    plaintext = os.getenv("NEXUS_KILL_CODE", "").strip()
    if plaintext:
        return hash_secret(plaintext)
    return None


def verify_kill_code(supplied_code: str, stored_hash: Optional[str]) -> bool:
    """Verify supplied kill code against DB-stored hash (if rotated) or env config."""
    if not isinstance(supplied_code, str) or not supplied_code.strip():
        return False
    code = supplied_code.strip()

    # Once a rotated kill code hash is stored in the database, it supersedes
    # any initial environment kill code so old codes cannot stay valid.
    if stored_hash:
        return verify_secret(code, stored_hash)

    # Otherwise fall back to env-configured kill code hash or plaintext
    env_hash = os.getenv("NEXUS_KILL_CODE_HASH", "").strip()
    if env_hash and verify_secret(code, env_hash):
        return True

    env_plain = os.getenv("NEXUS_KILL_CODE", "").strip()
    if env_plain and hmac.compare_digest(code, env_plain):
        return True

    return False


def is_kill_code_configured(db_kill_hash: Optional[str] = None) -> bool:
    """Return True if a kill code is configured via env or database."""
    return bool(
        db_kill_hash
        or os.getenv("NEXUS_KILL_CODE_HASH", "").strip()
        or os.getenv("NEXUS_KILL_CODE", "").strip()
    )


def get_allowed_origins() -> list:
    """Parse NEXUS_ALLOWED_ORIGINS comma-separated list for CORS."""
    raw = os.getenv("NEXUS_ALLOWED_ORIGINS", "").strip()
    if not raw:
        return ["http://127.0.0.1:8000", "http://localhost:8000"]
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def sanitize_log_text(text: str, max_len: int = 240) -> str:
    """Strip control characters and truncate text for safe audit logging."""
    if not isinstance(text, str):
        return ""
    cleaned = "".join(ch if ch >= " " or ch == "\n" else " " for ch in text)
    return cleaned.strip()[:max_len]


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self, max_events: int, window_seconds: int):
        self.max_events = max_events
        self.window_seconds = window_seconds
        self._events: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> Tuple[bool, int]:
        """Record an attempt for key; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_events:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self, key: Optional[str] = None) -> None:
        """Clear recorded events for one key or all keys."""
        with self._lock:
            if key is None:
                self._events.clear()
            else:
                self._events.pop(key, None)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add conservative security headers to every HTTP response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("X-XSS-Protection", "0")
        # Allow inline-free local assets, service worker, manifest, and Google Fonts for the UI
        path = request.url.path
        if path.startswith("/ui") or path.startswith("/static"):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; "
                "script-src 'self'; "
                "worker-src 'self'; "
                "manifest-src 'self'; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com data:; "
                "img-src 'self' data:; "
                "connect-src 'self' ws: wss:;",
            )
            response.headers.setdefault("Cache-Control", "no-store")
        elif path in ("/sw.js", "/manifest.webmanifest", "/manifest.json"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response
