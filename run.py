"""One-command launcher for NEXUS-01.

If .env does not exist, generates a secure local .env with random secrets
(operator admin token, per-agent tokens, and emergency Kill Code) and prints
them once to the console so you can sign in immediately.
"""

import json
import os
import secrets
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"


def ensure_local_env() -> None:
    if ENV_FILE.exists():
        return

    admin_token = f"nx_admin_{secrets.token_urlsafe(24)}"
    kill_code = f"KILL-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"
    agent_tokens = {
        "CHATGPT-01": f"nx_cgpt_{secrets.token_urlsafe(18)}",
        "GEMINI-01": f"nx_gem_{secrets.token_urlsafe(18)}",
        "CLAUDE-01": f"nx_cld_{secrets.token_urlsafe(18)}",
        "NEXUS-CORE": f"nx_core_{secrets.token_urlsafe(18)}",
    }

    content = "\n".join([
        "# Auto-generated local secrets — DO NOT commit this file.",
        f"NEXUS_ADMIN_TOKEN={admin_token}",
        f"NEXUS_KILL_CODE={kill_code}",
        f"NEXUS_AGENT_TOKENS={json.dumps(agent_tokens)}",
        "NEXUS_ALLOWED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000",
        "NEXUS_ENABLE_EXTERNAL_LLM=false",
        "",
    ])
    ENV_FILE.write_text(content, encoding="utf-8")
    try:
        os.chmod(ENV_FILE, 0o600)
    except OSError:
        pass

    print("=" * 64)
    print("NEXUS-01 generated secure local credentials in .env")
    print(f"  Operator Admin Token : {admin_token}")
    print(f"  Emergency Kill Code  : {kill_code}")
    print("  Open UI              : http://127.0.0.1:8000/ui")
    print("  API Docs             : http://127.0.0.1:8000/docs")
    print("=" * 64)


if __name__ == "__main__":
    ensure_local_env()
    host = os.getenv("NEXUS_HOST", "127.0.0.1")
    port = int(os.getenv("NEXUS_PORT", "8000"))
    uvicorn.run("Backend.main:app", host=host, port=port, reload=False)
