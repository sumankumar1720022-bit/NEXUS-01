"""Secure multi-provider LLM gateway for NEXUS-01.

API keys are read only from server-side environment variables. This module
never returns or logs secret values. Provider errors are deliberately
sanitized before they reach the UI.
"""
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import httpx2 as httpx
except ImportError:
    try:
        import httpx
    except ImportError:
        httpx = None

PROVIDER_ENV = {
    "openai": ("OPENAI_API_KEY", "OPENAI_MODEL", "gpt-4o-mini"),
    "gemini": ("GEMINI_API_KEY", "GEMINI_MODEL", "gemini-2.5-flash"),
    "anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "claude-sonnet-4-5"),
}
CONFIG_KEYS = {
    "NEXUS_AI_PROVIDER", "NEXUS_AI_FALLBACK_ENABLED",
    "NEXUS_ENABLE_EXTERNAL_LLM",
    "OPENAI_MODEL", "GEMINI_MODEL", "ANTHROPIC_MODEL",
}

_LAST_PROVIDER_ERROR = ""


def last_provider_error() -> str:
    """Return a sanitized diagnostic for the most recent provider attempt."""
    return _LAST_PROVIDER_ERROR


def _safe_provider_error(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status in (401, 403):
        return "Authentication rejected (check the provider key and account access)."
    if status == 429:
        return "Provider rate limit or quota reached (check usage and billing limits)."
    if status and status >= 500:
        return f"Provider service error (HTTP {status})."
    if status:
        return f"Provider request rejected (HTTP {status})."
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return "Provider request timed out."
    if "connect" in name or "network" in name:
        return "Could not connect to provider (check internet access)."
    return "Provider request failed. Check server logs for details; secret values are not shown."


def selected_provider() -> str:
    value = os.getenv("NEXUS_AI_PROVIDER", "auto").strip().lower()
    return value if value in {"auto", *PROVIDER_ENV} else "auto"


def provider_status() -> Dict[str, Any]:
    items = {}
    for name, (key_env, model_env, default_model) in PROVIDER_ENV.items():
        items[name] = {
            "configured": bool(os.getenv(key_env, "").strip()),
            "model": os.getenv(model_env, default_model).strip() or default_model,
            "key_env": key_env,
        }
    configured = [name for name, item in items.items() if item["configured"]]
    return {
        "selected_provider": selected_provider(),
        "fallback_enabled": os.getenv("NEXUS_AI_FALLBACK_ENABLED", "true").lower() == "true",
        "external_enabled": os.getenv("NEXUS_ENABLE_EXTERNAL_LLM", "true").lower() == "true",
        "providers": items,
        "available": configured,
        "active_provider": next((p for p in ([selected_provider()] if selected_provider() != "auto" else []) + configured if p in configured), configured[0] if configured else None),
    }


def save_provider_preferences(env_path: Path, provider: str, fallback: bool,
                              openai_model: str, gemini_model: str,
                              anthropic_model: str) -> None:
    provider = provider.strip().lower()
    if provider not in {"auto", *PROVIDER_ENV}:
        raise ValueError("Unsupported AI provider.")
    values = {
        "NEXUS_AI_PROVIDER": provider,
        "NEXUS_AI_FALLBACK_ENABLED": "true" if fallback else "false",
        "NEXUS_ENABLE_EXTERNAL_LLM": "true",
        "OPENAI_MODEL": _clean_model(openai_model, "gpt-4o-mini"),
        "GEMINI_MODEL": _clean_model(gemini_model, "gemini-2.5-flash"),
        "ANTHROPIC_MODEL": _clean_model(anthropic_model, "claude-sonnet-4-5"),
    }
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    seen = set()
    output = []
    for line in lines:
        match = re.match(r"^\s*(?:export\s+)?([A-Z0-9_]+)\s*=", line)
        if match and match.group(1) in CONFIG_KEYS:
            key = match.group(1)
            if key not in seen:
                output.append(f"{key}={values[key]}")
                seen.add(key)
        else:
            output.append(line)
    for key, value in values.items():
        if key not in seen:
            output.append(f"{key}={value}")
    data = "\n".join(output).rstrip() + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=".nexus-env-", dir=str(env_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp_name, 0o600)
        except OSError:
            pass
        os.replace(temp_name, env_path)
        try:
            os.chmod(env_path, 0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    os.environ.update(values)



def _write_private_env_values(env_path: Path, updates: Dict[str, str]) -> None:
    """Atomically update private .env values without disturbing unrelated settings."""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    seen = set()
    output = []
    for line in lines:
        match = re.match(r"^\s*(?:export\s+)?([A-Z0-9_]+)\s*=", line)
        if match and match.group(1) in updates:
            key = match.group(1)
            if key not in seen:
                output.append(f"{key}={updates[key]}")
                seen.add(key)
        else:
            output.append(line)
    for key, value in updates.items():
        if key not in seen:
            output.append(f"{key}={value}")
    data = "\n".join(output).rstrip() + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=".nexus-env-", dir=str(env_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp_name, 0o600)
        except OSError:
            pass
        os.replace(temp_name, env_path)
        try:
            os.chmod(env_path, 0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def save_provider_credential(env_path: Path, provider: str, api_key: str) -> None:
    """Save a provider key only to the private server-side .env file."""
    provider = (provider or "").strip().lower()
    if provider not in {"openai", "gemini"}:
        raise ValueError("Only OpenAI and Gemini credentials can be managed here.")
    if not isinstance(api_key, str):
        raise ValueError("API key must be text.")
    key = api_key.strip()
    if not key or len(key) > 4096 or "\n" in key or "\r" in key:
        raise ValueError("Enter a valid API key without line breaks.")
    if key.upper().startswith(("YOUR_", "PASTE_", "REPLACE_")):
        raise ValueError("Replace the example placeholder with your actual API key.")
    key_env = PROVIDER_ENV[provider][0]
    _write_private_env_values(env_path, {key_env: key})
    os.environ[key_env] = key


def delete_provider_credential(env_path: Path, provider: str) -> None:
    """Remove a provider key from the private server-side .env and runtime."""
    provider = (provider or "").strip().lower()
    if provider not in {"openai", "gemini"}:
        raise ValueError("Only OpenAI and Gemini credentials can be managed here.")
    key_env = PROVIDER_ENV[provider][0]
    _write_private_env_values(env_path, {key_env: ""})
    os.environ.pop(key_env, None)


def _clean_model(value: str, default: str) -> str:
    model = (value or "").strip()
    if not model:
        return default
    if len(model) > 120 or not re.fullmatch(r"[A-Za-z0-9._:-]+", model):
        raise ValueError("Model name contains unsupported characters.")
    return model


def _provider_order() -> List[str]:
    status = provider_status()
    available = status["available"]
    preferred = status["selected_provider"]
    if preferred == "auto":
        return available
    order = ([preferred] if preferred in available else []) + [p for p in available if p != preferred]
    return order if status["fallback_enabled"] else order[:1]


def _extract_openai(data: Dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str):
        return data["output_text"].strip()
    chunks = []
    for item in data.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                chunks.append(content.get("text", ""))
    return "\n".join(chunks).strip()


def _extract_gemini(data: Dict[str, Any]) -> str:
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    parts = candidates[0].get("content", {}).get("parts", [])
    return "\n".join(p.get("text", "") for p in parts if isinstance(p.get("text"), str)).strip()


async def _request_provider(provider: str, system_prompt: str, user_prompt: str,
                            timeout: float = 45.0) -> Tuple[str, str]:
    if httpx is None:
        raise RuntimeError("HTTP client dependency is unavailable.")
    key_env, model_env, default_model = PROVIDER_ENV[provider]
    key = os.getenv(key_env, "").strip()
    if not key:
        raise RuntimeError("Provider is not configured.")
    model = os.getenv(model_env, default_model).strip() or default_model
    async with httpx.AsyncClient(timeout=timeout) as client:
        if provider == "openai":
            response = await client.post(
                "https://api.openai.com/v1/responses",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "instructions": system_prompt,
                    "input": user_prompt,
                    "max_output_tokens": 1400,
                },
            )
            response.raise_for_status()
            answer = _extract_openai(response.json())
        elif provider == "gemini":
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {"maxOutputTokens": 1400, "temperature": 0.4},
                },
            )
            response.raise_for_status()
            answer = _extract_gemini(response.json())
        else:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": 1400,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                },
            )
            response.raise_for_status()
            content = response.json().get("content", [])
            answer = "\n".join(x.get("text", "") for x in content if x.get("type") == "text").strip()
    if not answer:
        raise RuntimeError("Provider returned an empty response.")
    return f"{provider}:{model}", answer


async def generate_with_provider(system_prompt: str, user_prompt: str,
                                 preferred: Optional[str] = None) -> Optional[Tuple[str, str]]:
    global _LAST_PROVIDER_ERROR
    _LAST_PROVIDER_ERROR = ""
    if os.getenv("NEXUS_ENABLE_EXTERNAL_LLM", "true").lower() != "true":
        _LAST_PROVIDER_ERROR = "External AI is disabled (set NEXUS_ENABLE_EXTERNAL_LLM=true)."
        return None
    order = _provider_order()
    if not order:
        _LAST_PROVIDER_ERROR = "No provider is configured. Add a server-side API key and select a provider."
        return None
    if preferred in PROVIDER_ENV and preferred in provider_status()["available"]:
        order = [preferred] + ([p for p in order if p != preferred] if provider_status()["fallback_enabled"] else [])
    failures = []
    for provider in order:
        try:
            result = await _request_provider(provider, system_prompt, user_prompt)
            _LAST_PROVIDER_ERROR = ""
            return result
        except Exception as exc:
            # Keep diagnostics useful without exposing response bodies, headers, or secrets.
            failures.append(f"{provider}: {_safe_provider_error(exc)}")
    _LAST_PROVIDER_ERROR = " All attempts failed: " + " ".join(failures)
    return None


async def test_provider(provider: str) -> Dict[str, str]:
    global _LAST_PROVIDER_ERROR
    _LAST_PROVIDER_ERROR = ""
    if provider not in PROVIDER_ENV:
        raise ValueError("Unsupported AI provider.")
    if provider not in provider_status()["available"]:
        _LAST_PROVIDER_ERROR = "No server-side API key is loaded for this provider. Check the private .env file and restart the server."
        raise ValueError(_LAST_PROVIDER_ERROR)
    try:
        label, answer = await _request_provider(
            provider,
            "You are testing a provider connection. Follow the user's instruction exactly.",
            "Reply with exactly: NEXUS_PROVIDER_OK",
            timeout=20.0,
        )
        if "NEXUS_PROVIDER_OK" not in answer:
            raise RuntimeError("Provider responded, but the test phrase did not match.")
        return {"provider": label, "status": "connected"}
    except Exception as exc:
        _LAST_PROVIDER_ERROR = _safe_provider_error(exc)
        raise RuntimeError(_LAST_PROVIDER_ERROR) from None
