
import sqlite3
import os
from pathlib import Path
from datetime import datetime, timezone


PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_DATABASE_PATH = PROJECT_ROOT / "data" / "nexus.db"


def get_database_path():
    custom_path = os.getenv("NEXUS_DATABASE_PATH")

    if custom_path:
        return Path(custom_path)

    return DEFAULT_DATABASE_PATH


def init_db(db_path=None):
    database_path = Path(db_path) if db_path else get_database_path()

    database_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(database_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        connection.commit()


def save_message(agent_id, content, db_path=None):
    database_path = Path(db_path) if db_path else get_database_path()

    database_path.parent.mkdir(parents=True, exist_ok=True)

    created_at = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(database_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO messages (agent_id, content, created_at)
            VALUES (?, ?, ?)
            """,
            (agent_id, content, created_at)
        )

        connection.commit()

        return cursor.lastrowid


def get_recent_messages(limit=50, db_path=None):
    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
    ):
        raise ValueError("Limit must be a positive integer.")

    database_path = Path(db_path) if db_path else get_database_path()

    if not database_path.exists():
        return []

    with sqlite3.connect(database_path) as connection:
        connection.row_factory = sqlite3.Row

        rows = connection.execute(
            """
            SELECT id, agent_id, content, created_at
            FROM messages
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,)
        ).fetchall()

        return [dict(row) for row in reversed(rows)]
