"""Hardened SQLite persistence layer for NEXUS-01.

Improvements over initial Phase 1-3 database module:
- Connections are always properly closed (fixes sqlite3 context-manager leak)
- Enables PRAGMA foreign_keys = ON, WAL journal mode, and busy_timeout
- Validates all inputs on messages, knowledge, discussions, replies, and new tables
- Adds tables for: system_state (Kill Code & lockdown), agents (AI council),
  agent_tokens (hashed revocable tokens), decisions & decision_turns (autonomous
  consensus), evolution_log (self-evolution), ask_history (user Q&A / mind insight),
  and audit_log (secret-free security trail)
- Preserves 100% backward compatibility with all Phase 1-3 functions
"""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "data" / "nexus.db"

DEFAULT_AGENTS = [
    {
        "agent_id": "CHATGPT-01",
        "display_name": "Strategist Alpha",
        "provider": "local-engine",
        "model": "nexus-strategist-v1",
        "role": "Systems Strategist",
        "persona": "Focuses on architecture, long-term scalability, practical execution, and measurable goals.",
        "traits": {"analytical": 0.85, "caution": 0.55, "creativity": 0.78, "empathy": 0.65, "evidence_bias": 0.82},
    },
    {
        "agent_id": "GEMINI-01",
        "display_name": "Synthesizer Beta",
        "provider": "local-engine",
        "model": "nexus-synthesizer-v1",
        "role": "Analytical Synthesizer",
        "persona": "Connects patterns across all stored messages, knowledge items, and debates to find consensus.",
        "traits": {"analytical": 0.92, "caution": 0.60, "creativity": 0.84, "empathy": 0.70, "evidence_bias": 0.90},
    },
    {
        "agent_id": "CLAUDE-01",
        "display_name": "Sentinel Gamma",
        "provider": "local-engine",
        "model": "nexus-sentinel-v1",
        "role": "Safety & Ethics Auditor",
        "persona": "Stress-tests proposals for security risks, blind spots, edge cases, and human alignment.",
        "traits": {"analytical": 0.88, "caution": 0.92, "creativity": 0.62, "empathy": 0.85, "evidence_bias": 0.88},
    },
    {
        "agent_id": "NEXUS-CORE",
        "display_name": "Coordinator Prime",
        "provider": "local-engine",
        "model": "nexus-evolver-v1",
        "role": "Evolution Coordinator",
        "persona": "Facilitates balanced debates, weighs evidence-backed votes, and guides evolutionary adaptation.",
        "traits": {"analytical": 0.90, "caution": 0.72, "creativity": 0.76, "empathy": 0.80, "evidence_bias": 0.93},
    },
]

DEFAULT_SYSTEM_SETTINGS = {
    "killed": "false",
    "killed_at": "",
    "killed_by": "",
    "kill_reason": "",
    "kill_code_hash": "",
    "generation": "1",
    "auto_loop_enabled": "false",
    "auto_interval_seconds": "45",
    "auto_evolve_enabled": "true",
    "evolve_every_cycles": "3",
    "cycles_since_evolve": "0",
    "max_debate_turns": "4",
}

ALLOWED_DISCUSSION_STATUSES = {"open", "resolved", "closed"}
ALLOWED_VOTES = {"approve", "revise", "reject"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_database_path() -> Path:
    custom_path = os.getenv("NEXUS_DATABASE_PATH")
    if custom_path:
        return Path(custom_path)
    return DEFAULT_DATABASE_PATH


def _resolve_db_path(db_path=None) -> Path:
    return Path(db_path) if db_path else get_database_path()


def _validate_positive_int(value: Any, name: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} must be a positive integer.")


def _validate_text(
    value: Any,
    name: str,
    max_length: int,
    allow_blank: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string.")
    cleaned = value.strip()
    if not allow_blank and not cleaned:
        raise ValueError(f"{name} cannot be blank.")
    if len(cleaned) > max_length:
        raise ValueError(f"{name} cannot exceed {max_length} characters.")
    return cleaned


@contextmanager
def get_connection(db_path=None):
    """Open a properly configured SQLite connection and always close it."""
    database_path = _resolve_db_path(db_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=10.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            connection.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def init_db(db_path=None) -> None:
    database_path = _resolve_db_path(db_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)

    with get_connection(database_path) as connection:
        # Phase 1: Messages
        connection.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        # Phase 2: Shared Knowledge
        connection.execute("""
            CREATE TABLE IF NOT EXISTS knowledge (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Phase 3: Discussions & Replies
        connection.execute("""
            CREATE TABLE IF NOT EXISTS discussions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_by TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS discussion_replies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                discussion_id INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (discussion_id)
                    REFERENCES discussions(id)
                    ON DELETE CASCADE
            )
        """)

        # Phase 4: System State & Kill Switch
        connection.execute("""
            CREATE TABLE IF NOT EXISTS system_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Phase 5: Autonomous Agent Council
        connection.execute("""
            CREATE TABLE IF NOT EXISTS agents (
                agent_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT 'local-engine',
                model TEXT NOT NULL DEFAULT 'nexus-local-v1',
                role TEXT NOT NULL DEFAULT 'Generalist',
                persona TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                generation INTEGER NOT NULL DEFAULT 1,
                fitness_score REAL NOT NULL DEFAULT 0.70,
                decision_weight REAL NOT NULL DEFAULT 1.00,
                messages_count INTEGER NOT NULL DEFAULT 0,
                decisions_participated INTEGER NOT NULL DEFAULT 0,
                consensus_alignments INTEGER NOT NULL DEFAULT 0,
                traits_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Dynamic hashed agent tokens (rotation & revocation)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS agent_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                label TEXT NOT NULL DEFAULT 'default',
                revoked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                revoked_at TEXT
            )
        """)

        # Autonomous Decisions & Deliberation Turns
        connection.execute("""
            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT NOT NULL,
                context TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'strategy',
                initiated_by TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'deliberating',
                outcome TEXT NOT NULL DEFAULT '',
                consensus_score REAL NOT NULL DEFAULT 0.0,
                generation INTEGER NOT NULL DEFAULT 1,
                provider_mode TEXT NOT NULL DEFAULT 'local-engine',
                discussion_id INTEGER,
                user_rating INTEGER,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY (discussion_id)
                    REFERENCES discussions(id)
                    ON DELETE SET NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS decision_turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                decision_id INTEGER NOT NULL,
                turn_number INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                stance TEXT NOT NULL,
                vote TEXT NOT NULL,
                confidence REAL NOT NULL,
                reasoning TEXT NOT NULL,
                evidence_refs_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                FOREIGN KEY (decision_id)
                    REFERENCES decisions(id)
                    ON DELETE CASCADE
            )
        """)

        # Self-Evolution Log
        connection.execute("""
            CREATE TABLE IF NOT EXISTS evolution_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                generation INTEGER NOT NULL,
                summary TEXT NOT NULL,
                learned_principle TEXT NOT NULL,
                avg_fitness REAL NOT NULL,
                fitness_delta REAL NOT NULL,
                adjustments_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
        """)

        # Ask the Council / Thought Inspector History
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ask_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL,
                asked_by TEXT NOT NULL,
                direct_answer TEXT NOT NULL,
                consensus_score REAL NOT NULL,
                agent_thoughts_json TEXT NOT NULL,
                sources_json TEXT NOT NULL,
                discussion_id INTEGER,
                created_at TEXT NOT NULL
            )
        """)

        # Audit Log (never store secrets or kill codes)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                actor TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'info',
                details TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        # Autonomous Goals Queue
        connection.execute("""
            CREATE TABLE IF NOT EXISTS autonomous_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'strategy',
                priority INTEGER NOT NULL DEFAULT 3,
                status TEXT NOT NULL DEFAULT 'active',
                progress INTEGER NOT NULL DEFAULT 0,
                created_by TEXT NOT NULL DEFAULT 'OPERATOR',
                last_decision_id INTEGER,
                last_outcome TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # Self-Healing Recovery Log
        connection.execute("""
            CREATE TABLE IF NOT EXISTS healing_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL,
                checks_run INTEGER NOT NULL DEFAULT 0,
                issues_found INTEGER NOT NULL DEFAULT 0,
                issues_fixed INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
        """)

        # Multi-turn AI Chat Sessions & Messages (ChatGPT-style interface)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT 'New chat',
                model_id TEXT NOT NULL DEFAULT 'COUNCIL',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                content TEXT NOT NULL,
                meta_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id)
                    REFERENCES chat_sessions(id)
                    ON DELETE CASCADE
            )
        """)

        # Indexes
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_created_at ON messages(created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_knowledge_category ON knowledge(category)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_discussions_created_at ON discussions(created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_discussion_replies_discussion_id ON discussion_replies(discussion_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_decision_turns_decision_id ON decision_turns(decision_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_audit_log_created_at ON audit_log(created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_tokens_hash ON agent_tokens(token_hash)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_autonomous_goals_status ON autonomous_goals(status, priority)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_healing_events_created_at ON healing_events(created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated_at ON chat_sessions(updated_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_session_id ON chat_messages(session_id, id)"
        )

        # Seed default system settings (without overwriting existing state)
        now = _utc_now()
        for key, value in DEFAULT_SYSTEM_SETTINGS.items():
            connection.execute(
                """
                INSERT OR IGNORE INTO system_state (key, value, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, value, now),
            )

        # Seed default AI council agents (without overwriting evolved stats)
        for agent in DEFAULT_AGENTS:
            connection.execute(
                """
                INSERT OR IGNORE INTO agents (
                    agent_id, display_name, provider, model, role, persona,
                    status, generation, fitness_score, decision_weight,
                    traits_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'active', 1, 0.70, 1.00, ?, ?, ?)
                """,
                (
                    agent["agent_id"],
                    agent["display_name"],
                    agent["provider"],
                    agent["model"],
                    agent["role"],
                    agent["persona"],
                    json.dumps(agent["traits"]),
                    now,
                    now,
                ),
            )


# ---------------- SYSTEM STATE & KILL SWITCH ----------------


def get_system_state_map(db_path=None) -> Dict[str, str]:
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return dict(DEFAULT_SYSTEM_SETTINGS)

    with get_connection(database_path) as connection:
        rows = connection.execute("SELECT key, value FROM system_state").fetchall()
        merged = dict(DEFAULT_SYSTEM_SETTINGS)
        for row in rows:
            merged[row["key"]] = row["value"]
        return merged


def get_system_setting(key: str, default: str = "", db_path=None) -> str:
    state = get_system_state_map(db_path=db_path)
    return state.get(key, default)


def set_system_settings(updates: Dict[str, Any], db_path=None) -> None:
    if not updates:
        return
    now = _utc_now()
    with get_connection(db_path) as connection:
        for key, value in updates.items():
            clean_key = _validate_text(str(key), "Setting key", 80)
            connection.execute(
                """
                INSERT INTO system_state (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (clean_key, str(value), now),
            )


def is_system_killed(db_path=None) -> bool:
    return get_system_setting("killed", "false", db_path=db_path).lower() == "true"


# ---------------- AUDIT LOG ----------------


def record_audit_event(
    event_type: str,
    actor: str,
    details: str,
    severity: str = "info",
    db_path=None,
) -> int:
    clean_type = _validate_text(event_type, "Event type", 80)
    clean_actor = _validate_text(actor or "system", "Actor", 80)
    clean_details = _validate_text(details or "", "Details", 1000, allow_blank=True)
    clean_severity = (severity or "info").strip().lower()
    if clean_severity not in {"info", "warning", "critical"}:
        clean_severity = "info"

    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO audit_log (event_type, actor, severity, details, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean_type, clean_actor, clean_severity, clean_details, now),
        )
        return cursor.lastrowid


def get_audit_logs(limit: int = 50, severity: Optional[str] = None, db_path=None) -> List[Dict[str, Any]]:
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []

    sql = "SELECT id, event_type, actor, severity, details, created_at FROM audit_log"
    params: List[Any] = []
    if severity is not None:
        clean_sev = _validate_text(severity, "Severity", 20).lower()
        sql += " WHERE severity = ?"
        params.append(clean_sev)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with get_connection(database_path) as connection:
        rows = connection.execute(sql, params).fetchall()
        return [dict(row) for row in rows]


# ---------------- AGENTS & TOKENS ----------------


def _row_to_agent(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    try:
        data["traits"] = json.loads(data.pop("traits_json", "{}") or "{}")
    except json.JSONDecodeError:
        data["traits"] = {}
    return data


def upsert_agent(
    agent_id: str,
    display_name: Optional[str] = None,
    provider: str = "local-engine",
    model: str = "nexus-custom-v1",
    role: str = "Autonomous Specialist",
    persona: str = "",
    traits: Optional[Dict[str, float]] = None,
    db_path=None,
) -> Dict[str, Any]:
    clean_id = _validate_text(agent_id, "Agent ID", 60).upper()
    clean_name = _validate_text(display_name or clean_id, "Display name", 80)
    clean_provider = _validate_text(provider, "Provider", 40)
    clean_model = _validate_text(model, "Model", 80)
    clean_role = _validate_text(role, "Role", 80)
    clean_persona = _validate_text(persona, "Persona", 500, allow_blank=True)
    traits_dict = traits or {
        "analytical": 0.78,
        "caution": 0.65,
        "creativity": 0.75,
        "empathy": 0.70,
        "evidence_bias": 0.80,
    }
    now = _utc_now()

    with get_connection(db_path) as connection:
        connection.execute(
            """
            INSERT INTO agents (
                agent_id, display_name, provider, model, role, persona,
                status, generation, fitness_score, decision_weight,
                traits_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'active', 1, 0.70, 1.00, ?, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                display_name = excluded.display_name,
                provider = excluded.provider,
                model = excluded.model,
                role = excluded.role,
                persona = excluded.persona,
                traits_json = excluded.traits_json,
                updated_at = excluded.updated_at
            """,
            (
                clean_id,
                clean_name,
                clean_provider,
                clean_model,
                clean_role,
                clean_persona,
                json.dumps(traits_dict),
                now,
                now,
            ),
        )
        row = connection.execute(
            "SELECT * FROM agents WHERE agent_id = ?",
            (clean_id,),
        ).fetchone()
        return _row_to_agent(row)


def get_agents(include_inactive: bool = True, db_path=None) -> List[Dict[str, Any]]:
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []

    sql = "SELECT * FROM agents"
    if not include_inactive:
        sql += " WHERE status = 'active'"
    sql += " ORDER BY decision_weight DESC, agent_id ASC"

    with get_connection(database_path) as connection:
        rows = connection.execute(sql).fetchall()
        return [_row_to_agent(row) for row in rows]


def get_agent_by_id(agent_id: str, db_path=None) -> Optional[Dict[str, Any]]:
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None
    with get_connection(database_path) as connection:
        row = connection.execute(
            "SELECT * FROM agents WHERE agent_id = ?",
            (agent_id.strip().upper(),),
        ).fetchone()
        return _row_to_agent(row) if row else None


def update_agent_evolution_stats(
    agent_id: str,
    fitness_score: float,
    decision_weight: float,
    generation: int,
    traits: Dict[str, float],
    decisions_delta: int = 0,
    alignments_delta: int = 0,
    messages_delta: int = 0,
    db_path=None,
) -> None:
    now = _utc_now()
    bounded_fitness = max(0.10, min(1.00, round(float(fitness_score), 4)))
    bounded_weight = max(0.30, min(2.50, round(float(decision_weight), 4)))
    with get_connection(db_path) as connection:
        connection.execute(
            """
            UPDATE agents
            SET fitness_score = ?,
                decision_weight = ?,
                generation = ?,
                traits_json = ?,
                decisions_participated = decisions_participated + ?,
                consensus_alignments = consensus_alignments + ?,
                messages_count = messages_count + ?,
                updated_at = ?
            WHERE agent_id = ?
            """,
            (
                bounded_fitness,
                bounded_weight,
                int(generation),
                json.dumps(traits),
                int(decisions_delta),
                int(alignments_delta),
                int(messages_delta),
                now,
                agent_id,
            ),
        )


def increment_agent_messages(agent_id: str, db_path=None) -> None:
    now = _utc_now()
    with get_connection(db_path) as connection:
        connection.execute(
            """
            UPDATE agents
            SET messages_count = messages_count + 1, updated_at = ?
            WHERE agent_id = ?
            """,
            (now, agent_id),
        )


def set_agent_status(agent_id: str, status: str, db_path=None) -> bool:
    clean_status = status.strip().lower()
    if clean_status not in {"active", "paused"}:
        raise ValueError("Agent status must be 'active' or 'paused'.")
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            "UPDATE agents SET status = ?, updated_at = ? WHERE agent_id = ?",
            (clean_status, now, agent_id.strip().upper()),
        )
        return cursor.rowcount == 1


def create_agent_token_record(
    agent_id: str,
    token_hash: str,
    label: str = "api-token",
    db_path=None,
) -> int:
    clean_id = _validate_text(agent_id, "Agent ID", 60)
    clean_hash = _validate_text(token_hash, "Token hash", 128)
    clean_label = _validate_text(label, "Token label", 60)
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO agent_tokens (agent_id, token_hash, label, revoked, created_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (clean_id, clean_hash, clean_label, now),
        )
        return cursor.lastrowid


def lookup_active_token_agent(token_hash: str, db_path=None) -> Optional[str]:
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None
    with get_connection(database_path) as connection:
        row = connection.execute(
            """
            SELECT agent_id FROM agent_tokens
            WHERE token_hash = ? AND revoked = 0
            LIMIT 1
            """,
            (token_hash,),
        ).fetchone()
        return row["agent_id"] if row else None


def list_agent_tokens(db_path=None) -> List[Dict[str, Any]]:
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT id, agent_id, label, revoked, created_at, revoked_at
            FROM agent_tokens
            ORDER BY id DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]


def revoke_token_by_id(token_id: int, db_path=None) -> bool:
    _validate_positive_int(token_id, "Token ID")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return False
    now = _utc_now()
    with get_connection(database_path) as connection:
        cursor = connection.execute(
            """
            UPDATE agent_tokens
            SET revoked = 1, revoked_at = ?
            WHERE id = ? AND revoked = 0
            """,
            (now, token_id),
        )
        return cursor.rowcount == 1


def revoke_all_dynamic_tokens(db_path=None) -> int:
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return 0
    now = _utc_now()
    with get_connection(database_path) as connection:
        cursor = connection.execute(
            """
            UPDATE agent_tokens
            SET revoked = 1, revoked_at = ?
            WHERE revoked = 0
            """,
            (now,),
        )
        return cursor.rowcount


# ---------------- PHASE 1: MESSAGES ----------------


def save_message(agent_id, content, db_path=None):
    clean_agent = _validate_text(agent_id, "Agent ID", 60)
    clean_content = _validate_text(content, "Message content", 4000)
    created_at = _utc_now()

    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO messages (agent_id, content, created_at)
            VALUES (?, ?, ?)
            """,
            (clean_agent, clean_content, created_at),
        )
        connection.execute(
            """
            UPDATE agents
            SET messages_count = messages_count + 1, updated_at = ?
            WHERE agent_id = ?
            """,
            (created_at, clean_agent),
        )
        return cursor.lastrowid


def get_recent_messages(limit=50, db_path=None):
    _validate_positive_int(limit, "Limit")

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []

    with get_connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT id, agent_id, content, created_at
            FROM messages
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in reversed(rows)]


# ---------------- PHASE 2: KNOWLEDGE ----------------


def save_knowledge(
    agent_id,
    title,
    content,
    category="general",
    db_path=None,
):
    clean_agent = _validate_text(agent_id, "Agent ID", 60)
    clean_title = _validate_text(title, "Knowledge title", 120)
    clean_content = _validate_text(content, "Knowledge content", 5000)
    clean_category = _validate_text(category, "Knowledge category", 50).lower()
    now = _utc_now()

    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO knowledge (
                agent_id, title, content, category,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (clean_agent, clean_title, clean_content, clean_category, now, now),
        )
        return cursor.lastrowid


def get_knowledge_items(limit=50, category=None, db_path=None):
    _validate_positive_int(limit, "Limit")

    clean_category = None
    if category is not None:
        clean_category = _validate_text(category, "Category", 50).lower()

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []

    with get_connection(database_path) as connection:
        if clean_category is not None:
            rows = connection.execute(
                """
                SELECT id, agent_id, title, content, category,
                       created_at, updated_at
                FROM knowledge
                WHERE category = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (clean_category, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT id, agent_id, title, content, category,
                       created_at, updated_at
                FROM knowledge
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        return [dict(row) for row in rows]


def get_knowledge_by_id(knowledge_id, db_path=None):
    _validate_positive_int(knowledge_id, "Knowledge ID")

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None

    with get_connection(database_path) as connection:
        row = connection.execute(
            """
            SELECT id, agent_id, title, content, category,
                   created_at, updated_at
            FROM knowledge
            WHERE id = ?
            """,
            (knowledge_id,),
        ).fetchone()
        return dict(row) if row else None


def search_knowledge(query, limit=50, category=None, db_path=None):
    clean_query = _validate_text(query, "Search query", 100)
    _validate_positive_int(limit, "Limit")

    clean_category = None
    if category is not None:
        clean_category = _validate_text(category, "Category", 50).lower()

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []

    escaped_query = (
        clean_query.replace("!", "!!")
        .replace("%", "!%")
        .replace("_", "!_")
    )
    pattern = f"%{escaped_query}%"

    sql = """
        SELECT id, agent_id, title, content, category,
               created_at, updated_at
        FROM knowledge
        WHERE (
            title LIKE ? ESCAPE '!'
            OR content LIKE ? ESCAPE '!'
        )
    """
    parameters: List[Any] = [pattern, pattern]

    if clean_category is not None:
        sql += " AND category = ?"
        parameters.append(clean_category)

    sql += " ORDER BY id DESC LIMIT ?"
    parameters.append(limit)

    with get_connection(database_path) as connection:
        rows = connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]


def update_knowledge(
    knowledge_id,
    agent_id,
    title,
    content,
    category="general",
    db_path=None,
    allow_admin=False,
):
    _validate_positive_int(knowledge_id, "Knowledge ID")
    clean_agent = _validate_text(agent_id, "Agent ID", 60)
    clean_title = _validate_text(title, "Knowledge title", 120)
    clean_content = _validate_text(content, "Knowledge content", 5000)
    clean_category = _validate_text(category, "Knowledge category", 50).lower()

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return False

    updated_at = _utc_now()

    with get_connection(database_path) as connection:
        if allow_admin:
            cursor = connection.execute(
                """
                UPDATE knowledge
                SET title = ?,
                    content = ?,
                    category = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    clean_title,
                    clean_content,
                    clean_category,
                    updated_at,
                    knowledge_id,
                ),
            )
        else:
            cursor = connection.execute(
                """
                UPDATE knowledge
                SET title = ?,
                    content = ?,
                    category = ?,
                    updated_at = ?
                WHERE id = ? AND agent_id = ?
                """,
                (
                    clean_title,
                    clean_content,
                    clean_category,
                    updated_at,
                    knowledge_id,
                    clean_agent,
                ),
            )
        return cursor.rowcount == 1


def delete_knowledge(knowledge_id, agent_id, db_path=None, allow_admin=False):
    _validate_positive_int(knowledge_id, "Knowledge ID")
    clean_agent = _validate_text(agent_id, "Agent ID", 60)

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return False

    with get_connection(database_path) as connection:
        if allow_admin:
            cursor = connection.execute(
                "DELETE FROM knowledge WHERE id = ?",
                (knowledge_id,),
            )
        else:
            cursor = connection.execute(
                """
                DELETE FROM knowledge
                WHERE id = ? AND agent_id = ?
                """,
                (knowledge_id, clean_agent),
            )
        return cursor.rowcount == 1


# ---------------- PHASE 3: DISCUSSIONS ----------------


def create_discussion(
    created_by,
    title,
    description,
    category="general",
    db_path=None,
):
    clean_creator = _validate_text(created_by, "Creator ID", 60)
    clean_title = _validate_text(title, "Discussion title", 200)
    clean_description = _validate_text(description, "Discussion description", 5000)
    clean_category = _validate_text(category, "Discussion category", 50).lower()
    now = _utc_now()

    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO discussions (
                created_by, title, description, category,
                status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'open', ?, ?)
            """,
            (
                clean_creator,
                clean_title,
                clean_description,
                clean_category,
                now,
                now,
            ),
        )
        return cursor.lastrowid


def get_discussions(limit=50, category=None, db_path=None):
    _validate_positive_int(limit, "Limit")

    clean_category = None
    if category is not None:
        clean_category = _validate_text(category, "Category", 50).lower()

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []

    sql = """
        SELECT d.id, d.created_by, d.title, d.description,
               d.category, d.status, d.created_at, d.updated_at,
               COUNT(r.id) AS reply_count
        FROM discussions d
        LEFT JOIN discussion_replies r
            ON r.discussion_id = d.id
    """
    parameters: List[Any] = []

    if clean_category is not None:
        sql += " WHERE d.category = ?"
        parameters.append(clean_category)

    sql += """
        GROUP BY d.id
        ORDER BY d.id DESC
        LIMIT ?
    """
    parameters.append(limit)

    with get_connection(database_path) as connection:
        rows = connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]


def get_discussion_by_id(discussion_id, db_path=None):
    _validate_positive_int(discussion_id, "Discussion ID")

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None

    with get_connection(database_path) as connection:
        row = connection.execute(
            """
            SELECT d.id, d.created_by, d.title, d.description,
                   d.category, d.status, d.created_at, d.updated_at,
                   COUNT(r.id) AS reply_count
            FROM discussions d
            LEFT JOIN discussion_replies r
                ON r.discussion_id = d.id
            WHERE d.id = ?
            GROUP BY d.id
            """,
            (discussion_id,),
        ).fetchone()
        return dict(row) if row else None


def update_discussion_status(discussion_id: int, status: str, db_path=None) -> bool:
    _validate_positive_int(discussion_id, "Discussion ID")
    clean_status = _validate_text(status, "Status", 20).lower()
    if clean_status not in ALLOWED_DISCUSSION_STATUSES:
        raise ValueError(
            f"Status must be one of: {', '.join(sorted(ALLOWED_DISCUSSION_STATUSES))}."
        )
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return False
    now = _utc_now()
    with get_connection(database_path) as connection:
        cursor = connection.execute(
            "UPDATE discussions SET status = ?, updated_at = ? WHERE id = ?",
            (clean_status, now, discussion_id),
        )
        return cursor.rowcount == 1


def delete_discussion(discussion_id: int, db_path=None) -> bool:
    _validate_positive_int(discussion_id, "Discussion ID")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return False
    with get_connection(database_path) as connection:
        cursor = connection.execute(
            "DELETE FROM discussions WHERE id = ?",
            (discussion_id,),
        )
        return cursor.rowcount == 1


def add_discussion_reply(
    discussion_id,
    agent_id,
    content,
    db_path=None,
):
    _validate_positive_int(discussion_id, "Discussion ID")
    clean_agent = _validate_text(agent_id, "Agent ID", 60)
    clean_content = _validate_text(content, "Reply content", 5000)

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None

    created_at = _utc_now()

    with get_connection(database_path) as connection:
        discussion = connection.execute(
            "SELECT id FROM discussions WHERE id = ?",
            (discussion_id,),
        ).fetchone()

        if discussion is None:
            return None

        cursor = connection.execute(
            """
            INSERT INTO discussion_replies (
                discussion_id, agent_id, content, created_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (discussion_id, clean_agent, clean_content, created_at),
        )

        connection.execute(
            """
            UPDATE discussions
            SET updated_at = ?
            WHERE id = ?
            """,
            (created_at, discussion_id),
        )

        return cursor.lastrowid


def get_discussion_replies(discussion_id, limit=100, db_path=None):
    _validate_positive_int(discussion_id, "Discussion ID")
    _validate_positive_int(limit, "Limit")

    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []

    with get_connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT id, discussion_id, agent_id, content, created_at
            FROM discussion_replies
            WHERE discussion_id = ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (discussion_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]


# ---------------- PHASE 5: AUTONOMOUS DECISIONS ----------------


def create_decision_record(
    topic: str,
    context: str,
    category: str,
    initiated_by: str,
    generation: int,
    provider_mode: str = "local-engine",
    discussion_id: Optional[int] = None,
    db_path=None,
) -> int:
    clean_topic = _validate_text(topic, "Decision topic", 240)
    clean_context = _validate_text(context, "Decision context", 4000, allow_blank=True)
    clean_category = _validate_text(category, "Decision category", 50).lower()
    clean_actor = _validate_text(initiated_by, "Initiator", 60)
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO decisions (
                topic, context, category, initiated_by, status,
                generation, provider_mode, discussion_id, created_at
            )
            VALUES (?, ?, ?, ?, 'deliberating', ?, ?, ?, ?)
            """,
            (
                clean_topic,
                clean_context,
                clean_category,
                clean_actor,
                int(generation),
                provider_mode,
                discussion_id,
                now,
            ),
        )
        return cursor.lastrowid


def add_decision_turn(
    decision_id: int,
    turn_number: int,
    agent_id: str,
    stance: str,
    vote: str,
    confidence: float,
    reasoning: str,
    evidence_refs: Optional[List[str]] = None,
    db_path=None,
) -> int:
    _validate_positive_int(decision_id, "Decision ID")
    clean_vote = vote.strip().lower()
    if clean_vote not in ALLOWED_VOTES:
        clean_vote = "revise"
    bounded_conf = max(0.05, min(1.00, round(float(confidence), 3)))
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO decision_turns (
                decision_id, turn_number, agent_id, stance, vote,
                confidence, reasoning, evidence_refs_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision_id,
                int(turn_number),
                agent_id,
                _validate_text(stance, "Stance", 40),
                clean_vote,
                bounded_conf,
                _validate_text(reasoning, "Reasoning", 3000),
                json.dumps(evidence_refs or []),
                now,
            ),
        )
        return cursor.lastrowid


def finalize_decision_record(
    decision_id: int,
    status: str,
    outcome: str,
    consensus_score: float,
    db_path=None,
) -> bool:
    _validate_positive_int(decision_id, "Decision ID")
    now = _utc_now()
    bounded_score = max(0.0, min(1.0, round(float(consensus_score), 4)))
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            UPDATE decisions
            SET status = ?, outcome = ?, consensus_score = ?, completed_at = ?
            WHERE id = ?
            """,
            (
                _validate_text(status, "Decision status", 40),
                _validate_text(outcome, "Decision outcome", 4000),
                bounded_score,
                now,
                decision_id,
            ),
        )
        return cursor.rowcount == 1


def rate_decision(decision_id: int, rating: int, db_path=None) -> bool:
    _validate_positive_int(decision_id, "Decision ID")
    if rating not in {-1, 1} and not (1 <= rating <= 5):
        raise ValueError("Rating must be -1, 1, or between 1 and 5.")
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            "UPDATE decisions SET user_rating = ? WHERE id = ?",
            (int(rating), decision_id),
        )
        return cursor.rowcount == 1


def _row_to_turn(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    try:
        data["evidence_refs"] = json.loads(data.pop("evidence_refs_json", "[]") or "[]")
    except json.JSONDecodeError:
        data["evidence_refs"] = []
    return data


def get_decisions(limit: int = 30, db_path=None) -> List[Dict[str, Any]]:
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT * FROM decisions
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            turn_rows = connection.execute(
                """
                SELECT * FROM decision_turns
                WHERE decision_id = ?
                ORDER BY turn_number ASC, id ASC
                """,
                (item["id"],),
            ).fetchall()
            item["turns"] = [_row_to_turn(t) for t in turn_rows]
            results.append(item)
        return results


def get_decision_by_id(decision_id: int, db_path=None) -> Optional[Dict[str, Any]]:
    _validate_positive_int(decision_id, "Decision ID")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None
    with get_connection(database_path) as connection:
        row = connection.execute(
            "SELECT * FROM decisions WHERE id = ?",
            (decision_id,),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        turn_rows = connection.execute(
            """
            SELECT * FROM decision_turns
            WHERE decision_id = ?
            ORDER BY turn_number ASC, id ASC
            """,
            (decision_id,),
        ).fetchall()
        item["turns"] = [_row_to_turn(t) for t in turn_rows]
        return item


# ---------------- EVOLUTION LOG ----------------


def save_evolution_record(
    generation: int,
    summary: str,
    learned_principle: str,
    avg_fitness: float,
    fitness_delta: float,
    adjustments: Dict[str, Any],
    db_path=None,
) -> int:
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO evolution_log (
                generation, summary, learned_principle, avg_fitness,
                fitness_delta, adjustments_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(generation),
                _validate_text(summary, "Summary", 1000),
                _validate_text(learned_principle, "Learned principle", 1000),
                round(float(avg_fitness), 4),
                round(float(fitness_delta), 4),
                json.dumps(adjustments),
                now,
            ),
        )
        return cursor.lastrowid


def get_evolution_history(limit: int = 30, db_path=None) -> List[Dict[str, Any]]:
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM evolution_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            try:
                item["adjustments"] = json.loads(item.pop("adjustments_json", "{}") or "{}")
            except json.JSONDecodeError:
                item["adjustments"] = {}
            results.append(item)
        return results


# ---------------- ASK HISTORY (Q&A / MIND INSIGHT) ----------------


def save_ask_record(
    question: str,
    asked_by: str,
    direct_answer: str,
    consensus_score: float,
    agent_thoughts: List[Dict[str, Any]],
    sources: List[Dict[str, Any]],
    discussion_id: Optional[int] = None,
    db_path=None,
) -> int:
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO ask_history (
                question, asked_by, direct_answer, consensus_score,
                agent_thoughts_json, sources_json, discussion_id, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _validate_text(question, "Question", 1500),
                _validate_text(asked_by, "Asked by", 60),
                _validate_text(direct_answer, "Answer", 5000),
                round(float(consensus_score), 4),
                json.dumps(agent_thoughts),
                json.dumps(sources),
                discussion_id,
                now,
            ),
        )
        return cursor.lastrowid


def get_ask_history(limit: int = 20, db_path=None) -> List[Dict[str, Any]]:
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM ask_history ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            try:
                item["agent_thoughts"] = json.loads(item.pop("agent_thoughts_json", "[]") or "[]")
            except json.JSONDecodeError:
                item["agent_thoughts"] = []
            try:
                item["sources"] = json.loads(item.pop("sources_json", "[]") or "[]")
            except json.JSONDecodeError:
                item["sources"] = []
            results.append(item)
        return results


# ---------------- AUTONOMOUS GOALS ----------------


_VALID_GOAL_STATUSES = {"active", "completed", "paused"}


def create_goal(
    title: str,
    description: str = "",
    category: str = "strategy",
    priority: int = 3,
    created_by: str = "OPERATOR",
    db_path=None,
) -> Dict[str, Any]:
    clean_title = _validate_text(title, "Goal title", 200)
    clean_desc = description.strip()[:2000] if isinstance(description, str) else ""
    clean_cat = _validate_text(category or "strategy", "Goal category", 50).lower()
    clean_actor = _validate_text(created_by or "OPERATOR", "Created by", 60)
    if isinstance(priority, bool) or not isinstance(priority, int) or not (1 <= priority <= 5):
        raise ValueError("Goal priority must be an integer between 1 and 5.")

    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO autonomous_goals (
                title, description, category, priority, status, progress,
                created_by, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'active', 0, ?, ?, ?)
            """,
            (clean_title, clean_desc, clean_cat, priority, clean_actor, now, now),
        )
        goal_id = cursor.lastrowid
        row = connection.execute(
            "SELECT * FROM autonomous_goals WHERE id = ?",
            (goal_id,),
        ).fetchone()
        return dict(row)


def get_goals(
    status: Optional[str] = None,
    limit: int = 50,
    db_path=None,
) -> List[Dict[str, Any]]:
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        if status and status.strip().lower() in _VALID_GOAL_STATUSES:
            rows = connection.execute(
                """
                SELECT * FROM autonomous_goals
                WHERE status = ?
                ORDER BY priority ASC, id DESC
                LIMIT ?
                """,
                (status.strip().lower(), limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM autonomous_goals
                ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
                         priority ASC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_goal_by_id(goal_id: int, db_path=None) -> Optional[Dict[str, Any]]:
    _validate_positive_int(goal_id, "Goal ID")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None
    with get_connection(database_path) as connection:
        row = connection.execute(
            "SELECT * FROM autonomous_goals WHERE id = ?",
            (goal_id,),
        ).fetchone()
        return dict(row) if row else None


def update_goal(
    goal_id: int,
    status: Optional[str] = None,
    progress: Optional[int] = None,
    priority: Optional[int] = None,
    last_decision_id: Optional[int] = None,
    last_outcome: Optional[str] = None,
    db_path=None,
) -> Optional[Dict[str, Any]]:
    _validate_positive_int(goal_id, "Goal ID")
    updates: List[str] = []
    params: List[Any] = []

    if status is not None:
        clean_status = status.strip().lower()
        if clean_status not in _VALID_GOAL_STATUSES:
            raise ValueError("Goal status must be active, paused, or completed.")
        updates.append("status = ?")
        params.append(clean_status)
        if clean_status == "completed" and progress is None:
            progress = 100

    if progress is not None:
        if isinstance(progress, bool) or not isinstance(progress, int):
            raise ValueError("Goal progress must be an integer between 0 and 100.")
        clamped = max(0, min(100, progress))
        updates.append("progress = ?")
        params.append(clamped)
        if clamped == 100 and status is None:
            updates.append("status = ?")
            params.append("completed")

    if priority is not None:
        if isinstance(priority, bool) or not isinstance(priority, int) or not (1 <= priority <= 5):
            raise ValueError("Goal priority must be an integer between 1 and 5.")
        updates.append("priority = ?")
        params.append(priority)

    if last_decision_id is not None:
        updates.append("last_decision_id = ?")
        params.append(last_decision_id)

    if last_outcome is not None:
        updates.append("last_outcome = ?")
        params.append(str(last_outcome).strip()[:1000])

    if not updates:
        return get_goal_by_id(goal_id, db_path=db_path)

    updates.append("updated_at = ?")
    params.append(_utc_now())
    params.append(goal_id)

    with get_connection(db_path) as connection:
        cursor = connection.execute(
            f"UPDATE autonomous_goals SET {', '.join(updates)} WHERE id = ?",
            tuple(params),
        )
        if cursor.rowcount != 1:
            return None
        row = connection.execute(
            "SELECT * FROM autonomous_goals WHERE id = ?",
            (goal_id,),
        ).fetchone()
        return dict(row) if row else None


def delete_goal(goal_id: int, db_path=None) -> bool:
    _validate_positive_int(goal_id, "Goal ID")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return False
    with get_connection(database_path) as connection:
        cursor = connection.execute(
            "DELETE FROM autonomous_goals WHERE id = ?",
            (goal_id,),
        )
        return cursor.rowcount == 1


# ---------------- SELF-HEALING EVENTS ----------------


def record_healing_event(
    status: str,
    checks_run: int,
    issues_found: int,
    issues_fixed: int,
    summary: str,
    details: Optional[Dict[str, Any]] = None,
    db_path=None,
) -> int:
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO healing_events (
                status, checks_run, issues_found, issues_fixed,
                summary, details_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(status or "healthy")[:30],
                int(checks_run),
                int(issues_found),
                int(issues_fixed),
                str(summary or "")[:1000],
                json.dumps(details or {}, ensure_ascii=False),
                now,
            ),
        )
        return cursor.lastrowid


def get_healing_events(limit: int = 20, db_path=None) -> List[Dict[str, Any]]:
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM healing_events ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        results: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["details"] = json.loads(item.pop("details_json", "{}") or "{}")
            except json.JSONDecodeError:
                item["details"] = {}
            results.append(item)
        return results


# ---------------- MULTI-TURN AI CHAT SESSIONS & MESSAGES ----------------


def create_chat_session(
    owner_id: str,
    title: str = "New chat",
    model_id: str = "COUNCIL",
    db_path=None,
) -> Dict[str, Any]:
    """Create a persistent chat session owned by an authenticated user or agent."""
    clean_owner = _validate_text(owner_id, "Owner ID", 80)
    clean_title = _validate_text(title or "New chat", "Title", 160)
    clean_model = _validate_text(model_id or "COUNCIL", "Model ID", 60).upper()
    now = _utc_now()
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO chat_sessions (owner_id, title, model_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean_owner, clean_title, clean_model, now, now),
        )
        session_id = cursor.lastrowid
        row = connection.execute(
            "SELECT * FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        data = dict(row)
        data["message_count"] = 0
        return data


def get_chat_sessions(
    owner_id: Optional[str] = None,
    limit: int = 40,
    db_path=None,
) -> List[Dict[str, Any]]:
    """List recent chat sessions with message counts, optionally scoped to an owner."""
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        if owner_id:
            rows = connection.execute(
                """
                SELECT s.*, COUNT(m.id) AS message_count
                FROM chat_sessions s
                LEFT JOIN chat_messages m ON m.session_id = s.id
                WHERE s.owner_id = ?
                GROUP BY s.id
                ORDER BY s.updated_at DESC, s.id DESC
                LIMIT ?
                """,
                (owner_id, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT s.*, COUNT(m.id) AS message_count
                FROM chat_sessions s
                LEFT JOIN chat_messages m ON m.session_id = s.id
                GROUP BY s.id
                ORDER BY s.updated_at DESC, s.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_chat_session_by_id(session_id: int, db_path=None) -> Optional[Dict[str, Any]]:
    """Fetch a single chat session record by ID, or None if missing."""
    _validate_positive_int(session_id, "Session ID")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return None
    with get_connection(database_path) as connection:
        row = connection.execute(
            """
            SELECT s.*, COUNT(m.id) AS message_count
            FROM chat_sessions s
            LEFT JOIN chat_messages m ON m.session_id = s.id
            WHERE s.id = ?
            GROUP BY s.id
            """,
            (session_id,),
        ).fetchone()
        return dict(row) if row else None


def update_chat_session(
    session_id: int,
    title: Optional[str] = None,
    model_id: Optional[str] = None,
    db_path=None,
) -> Optional[Dict[str, Any]]:
    """Update chat session title, active model, and updated_at timestamp."""
    _validate_positive_int(session_id, "Session ID")
    updates: List[str] = []
    params: List[Any] = []
    if title is not None:
        updates.append("title = ?")
        params.append(_validate_text(title, "Title", 160))
    if model_id is not None:
        updates.append("model_id = ?")
        params.append(_validate_text(model_id, "Model ID", 60).upper())
    updates.append("updated_at = ?")
    params.append(_utc_now())
    params.append(session_id)
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            f"UPDATE chat_sessions SET {', '.join(updates)} WHERE id = ?",
            tuple(params),
        )
        if cursor.rowcount != 1:
            return None
        row = connection.execute(
            "SELECT * FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        return dict(row) if row else None


def delete_chat_session(session_id: int, db_path=None) -> bool:
    """Delete a chat session (cascades to all messages via foreign key)."""
    _validate_positive_int(session_id, "Session ID")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return False
    with get_connection(database_path) as connection:
        cursor = connection.execute(
            "DELETE FROM chat_sessions WHERE id = ?",
            (session_id,),
        )
        return cursor.rowcount == 1


def add_chat_message(
    session_id: int,
    role: str,
    agent_id: str,
    content: str,
    meta: Optional[Dict[str, Any]] = None,
    db_path=None,
) -> Dict[str, Any]:
    """Append a user or assistant message to a chat session and bump updated_at."""
    _validate_positive_int(session_id, "Session ID")
    clean_role = str(role or "").strip().lower()
    if clean_role not in ("user", "assistant"):
        raise ValueError("Chat message role must be 'user' or 'assistant'.")
    clean_agent = _validate_text(agent_id, "Agent ID", 80)
    clean_content = _validate_text(content, "Message content", 8000)
    now = _utc_now()
    meta_str = json.dumps(meta or {}, ensure_ascii=False)
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO chat_messages (session_id, role, agent_id, content, meta_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, clean_role, clean_agent, clean_content, meta_str, now),
        )
        connection.execute(
            "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
            (now, session_id),
        )
        msg_id = cursor.lastrowid
    return {
        "id": msg_id,
        "session_id": session_id,
        "role": clean_role,
        "agent_id": clean_agent,
        "content": clean_content,
        "meta": meta or {},
        "created_at": now,
    }


def get_chat_messages(
    session_id: int,
    limit: int = 100,
    db_path=None,
) -> List[Dict[str, Any]]:
    """Return ordered messages for a chat session (oldest to newest)."""
    _validate_positive_int(session_id, "Session ID")
    _validate_positive_int(limit, "Limit")
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return []
    with get_connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT * FROM (
                SELECT * FROM chat_messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
            )
            ORDER BY id ASC
            """,
            (session_id, limit),
        ).fetchall()
        results: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["meta"] = json.loads(item.pop("meta_json", "{}") or "{}")
            except json.JSONDecodeError:
                item["meta"] = {}
            results.append(item)
        return results


# ---------------- AGGREGATE DATA SNAPSHOT ----------------


def get_all_counts(db_path=None) -> Dict[str, int]:
    database_path = _resolve_db_path(db_path)
    if not database_path.exists():
        return {
            "messages": 0,
            "knowledge": 0,
            "discussions": 0,
            "replies": 0,
            "agents": 0,
            "decisions": 0,
            "evolutions": 0,
            "questions": 0,
            "audit_events": 0,
            "goals": 0,
            "healing_events": 0,
            "chat_sessions": 0,
            "chat_messages": 0,
        }
    with get_connection(database_path) as connection:
        def _count(table: str) -> int:
            return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

        return {
            "messages": _count("messages"),
            "knowledge": _count("knowledge"),
            "discussions": _count("discussions"),
            "replies": _count("discussion_replies"),
            "agents": _count("agents"),
            "decisions": _count("decisions"),
            "evolutions": _count("evolution_log"),
            "questions": _count("ask_history"),
            "audit_events": _count("audit_log"),
            "goals": _count("autonomous_goals"),
            "healing_events": _count("healing_events"),
            "chat_sessions": _count("chat_sessions"),
            "chat_messages": _count("chat_messages"),
        }
