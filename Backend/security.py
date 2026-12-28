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
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Tuple

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("nexus.security")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# PBKDF2 parameters for kill-code hashing
_PBKDF2_ITERATIONS = 120_000
_KILL_HASH_PREFIX = "pbkdf2_sha256$"

# GitHub token prefixes (official GitHub token formats)
_GITHUB_TOKEN_PREFIXES = ("ghp_", "github_pat_", "gho_", "ghu_", "ghs_", "ghr_")

# In-memory cache of SHA-256(token) -> (expires_monotonic, result_dict)
# Plaintext tokens are NEVER stored, cached, or logged.
_github_token_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_github_cache_lock = threading.Lock()
_GITHUB_CACHE_TTL_OK = 120.0
_GITHUB_CACHE_TTL_ERR = 8.0

# Track .env mtime so live edits to .env take effect without server restart
_env_cache_lock = threading.Lock()
_env_last_mtime_ns: Optional[int] = None
_env_initial_mtime_ns: Optional[int] = None
_env_file_values: Dict[str, str] = {}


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


def normalize_supplied_token(raw_token: str) -> str:
    """Strip common copy-paste artifacts from a pasted token.

    Handles surrounding whitespace, duplicate 'Bearer ' prefix, matching outer
    quotes, and pasted 'NEXUS_ADMIN_TOKEN=...' lines without altering the token.
    """
    if not isinstance(raw_token, str):
        return ""
    token = raw_token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if token.startswith("NEXUS_ADMIN_TOKEN="):
        token = token.split("=", 1)[1].strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'"):
        token = token[1:-1].strip()
    return token


def parse_env_file(env_path: Path) -> Dict[str, str]:
    """Parse a .env file safely (supports UTF-8 BOM, CRLF, export prefix, quotes)."""
    if not env_path.exists():
        return {}
    values: Dict[str, str] = {}
    try:
        content = env_path.read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _get_live_env_file_path() -> Path:
    custom = os.getenv("NEXUS_ENV_FILE", "").strip()
    return Path(custom) if custom else (_PROJECT_ROOT / ".env")


def record_initial_env_mtime(env_path: Optional[Path] = None) -> None:
    """Record the .env mtime seen at startup so later edits can be hot-loaded."""
    global _env_initial_mtime_ns, _env_last_mtime_ns, _env_file_values
    target = env_path or _get_live_env_file_path()
    with _env_cache_lock:
        if target.exists():
            try:
                mtime = target.stat().st_mtime_ns
            except OSError:
                mtime = None
            _env_initial_mtime_ns = mtime
            _env_last_mtime_ns = mtime
            _env_file_values = parse_env_file(target)
        else:
            _env_initial_mtime_ns = None
            _env_last_mtime_ns = None
            _env_file_values = {}


def get_updated_env_file_value(key: str, env_path: Optional[Path] = None) -> Optional[str]:
    """Return a value from .env ONLY if the .env file changed after startup."""
    global _env_last_mtime_ns, _env_file_values
    target = env_path or _get_live_env_file_path()
    if not target.exists():
        return None
    try:
        mtime = target.stat().st_mtime_ns
    except OSError:
        return None
    with _env_cache_lock:
        if mtime != _env_last_mtime_ns:
            _env_file_values = parse_env_file(target)
            _env_last_mtime_ns = mtime
        if _env_initial_mtime_ns is not None and mtime == _env_initial_mtime_ns:
            return None
        val = _env_file_values.get(key, "").strip()
        return val or None


def load_env_file_into_os(env_path: Path, override: bool = False) -> bool:
    """Load .env into os.environ, treating blank env vars as unset."""
    values = parse_env_file(env_path)
    if not values:
        return False
    for key, val in values.items():
        existing = os.environ.get(key)
        if override or existing is None or existing == "":
            os.environ[key] = val
    return True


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
        if clean_id and isinstance(token, str) and token.strip():
            cleaned[clean_id] = token.strip()
    return cleaned


def load_live_env_agent_tokens() -> Dict[str, str]:
    """Return agent tokens from env merged with any hot-edited .env updates."""
    tokens = load_env_agent_tokens()
    raw_live = get_updated_env_file_value("NEXUS_AGENT_TOKENS")
    if raw_live:
        try:
            data = json.loads(raw_live)
            if isinstance(data, dict):
                for agent_id, token in data.items():
                    clean_id = str(agent_id).strip()
                    if clean_id and isinstance(token, str) and token.strip():
                        tokens[clean_id] = token.strip()
        except json.JSONDecodeError:
            pass
    return tokens


def load_admin_token() -> Optional[str]:
    """Load optional NEXUS_ADMIN_TOKEN for human operator/admin actions."""
    token = normalize_supplied_token(os.getenv("NEXUS_ADMIN_TOKEN", ""))
    return token or None


def load_live_admin_token() -> Optional[str]:
    """Return active admin token (checking os.environ first, then hot-edited .env)."""
    updated = get_updated_env_file_value("NEXUS_ADMIN_TOKEN")
    if updated:
        return normalize_supplied_token(updated)
    return load_admin_token()


def looks_like_github_token(token: str) -> bool:
    """Return True if token matches an official GitHub token prefix."""
    return isinstance(token, str) and token.startswith(_GITHUB_TOKEN_PREFIXES) and len(token) >= 20


def is_github_auth_enabled() -> bool:
    """Return True when live GitHub token verification is enabled."""
    return os.getenv("NEXUS_GITHUB_AUTH_ENABLED", "true").strip().lower() not in (
        "0", "false", "no", "off",
    )


def get_linked_github_repo(project_root: Optional[Path] = None) -> Optional[str]:
    """Detect linked GitHub repository ('owner/repo') from env or .git/config."""
    configured = os.getenv("NEXUS_GITHUB_REPO", "").strip()
    if configured and "/" in configured:
        return configured.removesuffix(".git").strip("/")

    root = project_root or _PROJECT_ROOT
    git_config = root / ".git" / "config"
    if not git_config.exists():
        return None
    try:
        text = git_config.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    # Match remote "origin" URL in .git/config
    m = re.search(
        r'\[remote\s+"origin"\][^\[]*?url\s*=\s*(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?\s*$',
        text,
        re.MULTILINE,
    )
    if m:
        return m.group(1).strip("/")
    return None


def get_github_admin_users(project_root: Optional[Path] = None) -> set:
    """Return lowercase GitHub logins authorized for NEXUS-01 Admin access."""
    raw = os.getenv("NEXUS_GITHUB_ADMIN_USERS", "").strip()
    if raw:
        return {u.strip().lstrip("@").lower() for u in raw.split(",") if u.strip()}
    repo = get_linked_github_repo(project_root)
    if repo and "/" in repo:
        owner = repo.split("/", 1)[0].strip().lower()
        if owner:
            return {owner}
    return set()


def clear_github_token_cache() -> None:
    """Clear in-memory GitHub verification cache (primarily for tests)."""
    with _github_cache_lock:
        _github_token_cache.clear()


def _github_api_get_json(url: str, token: str, timeout: float = 8.0) -> Tuple[int, Optional[Dict[str, Any]]]:
    """Execute a minimal stdlib HTTPS GET request to the GitHub API."""
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "NEXUS-01-Auth/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8", errors="ignore")
            data = json.loads(body) if body else {}
            return status, data if isinstance(data, dict) else {}
    except urllib.error.HTTPError as err:
        try:
            body = err.read().decode("utf-8", errors="ignore")
            data = json.loads(body) if body else {}
        except Exception:
            data = {}
        return err.code, data if isinstance(data, dict) else {}


def verify_github_admin_token(token: str, force_refresh: bool = False) -> Dict[str, Any]:
    """Verify a GitHub token directly against GitHub API and check admin ownership.

    Returns a dict with:
      - ok: bool
      - status_code: int (200, 401, 403, 503)
      - reason: str (machine-readable status)
      - message: str (user-facing safe explanation, never contains the token)
      - identity: Optional[dict] when ok=True
    """
    cleaned = normalize_supplied_token(token)
    if not looks_like_github_token(cleaned):
        return {
            "ok": False,
            "status_code": 401,
            "reason": "not_github_token",
            "message": "Not a GitHub token.",
            "identity": None,
        }

    if not is_github_auth_enabled():
        return {
            "ok": False,
            "status_code": 401,
            "reason": "github_auth_disabled",
            "message": "GitHub token verification is disabled (NEXUS_GITHUB_AUTH_ENABLED=false).",
            "identity": None,
        }

    cache_key = hash_token_lookup(cleaned)
    now = time.monotonic()
    if not force_refresh:
        with _github_cache_lock:
            cached = _github_token_cache.get(cache_key)
            if cached and cached[0] > now:
                return cached[1]

    repo = get_linked_github_repo()
    allowed_admins = get_github_admin_users()

    try:
        user_status, user_data = _github_api_get_json("https://api.github.com/user", cleaned)
    except Exception:
        result = {
            "ok": False,
            "status_code": 503,
            "reason": "github_unreachable",
            "message": (
                "Could not reach GitHub API to verify your token. "
                "Check internet connectivity or use your .env NEXUS_ADMIN_TOKEN."
            ),
            "identity": None,
        }
        return result

    if user_status in (401, 403):
        result = {
            "ok": False,
            "status_code": 401,
            "reason": "github_token_invalid",
            "message": (
                "GitHub rejected this token (invalid, expired, or revoked). "
                "Please enter a currently valid GitHub token or your .env NEXUS_ADMIN_TOKEN."
            ),
            "identity": None,
        }
        with _github_cache_lock:
            _github_token_cache[cache_key] = (now + _GITHUB_CACHE_TTL_ERR, result)
        return result

    if user_status != 200 or not user_data or not user_data.get("login"):
        result = {
            "ok": False,
            "status_code": 503,
            "reason": "github_api_error",
            "message": f"GitHub verification returned HTTP {user_status}. Please try again.",
            "identity": None,
        }
        return result

    login = str(user_data["login"]).strip()
    is_authorized = login.lower() in allowed_admins

    # If not directly listed in allowed_admins, verify repo admin permission when repo is linked
    if not is_authorized and repo:
        try:
            repo_status, repo_data = _github_api_get_json(
                f"https://api.github.com/repos/{repo}",
                cleaned,
            )
            if repo_status == 200 and isinstance(repo_data, dict):
                perms = repo_data.get("permissions") or {}
                owner_login = str((repo_data.get("owner") or {}).get("login") or "").lower()
                if perms.get("admin") is True or (owner_login and owner_login == login.lower()):
                    is_authorized = True
        except Exception:
            pass

    if not is_authorized:
        target_label = f"repository '{repo}'" if repo else "this NEXUS-01 instance"
        result = {
            "ok": False,
            "status_code": 403,
            "reason": "github_user_not_authorized",
            "message": (
                f"GitHub token is valid for @{login}, but @{login} is not authorized "
                f"as Admin for {target_label}."
            ),
            "identity": None,
        }
        with _github_cache_lock:
            _github_token_cache[cache_key] = (now + _GITHUB_CACHE_TTL_ERR, result)
        return result

    identity = {
        "agent_id": "OPERATOR",
        "is_admin": True,
        "auth_method": "github",
        "github_user": login,
        "github_repo": repo,
    }
    result = {
        "ok": True,
        "status_code": 200,
        "reason": "verified",
        "message": f"Verified with GitHub as @{login}.",
        "identity": identity,
    }
    with _github_cache_lock:
        _github_token_cache[cache_key] = (now + _GITHUB_CACHE_TTL_OK, result)
    return result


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
        elif path.startswith("/auth/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif path in ("/sw.js", "/manifest.webmanifest", "/manifest.json"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response
