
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
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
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


def save_knowledge(
    agent_id,
    title,
    content,
    category="general",
    db_path=None
):
    database_path = Path(db_path) if db_path else get_database_path()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(database_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO knowledge (
                agent_id, title, content, category,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (agent_id, title, content, category, now, now)
        )
        connection.commit()
        return cursor.lastrowid


def get_knowledge_items(limit=50, category=None, db_path=None):
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("Limit must be a positive integer.")

    database_path = Path(db_path) if db_path else get_database_path()
    if not database_path.exists():
        return []

    with sqlite3.connect(database_path) as connection:
        connection.row_factory = sqlite3.Row

        if category is not None:
            rows = connection.execute(
                """
                SELECT id, agent_id, title, content, category,
                       created_at, updated_at
                FROM knowledge
                WHERE category = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (category, limit)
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
                (limit,)
            ).fetchall()

        return [dict(row) for row in rows]


def get_knowledge_by_id(knowledge_id, db_path=None):
    if (
        not isinstance(knowledge_id, int)
        or isinstance(knowledge_id, bool)
        or knowledge_id < 1
    ):
        raise ValueError("Knowledge ID must be a positive integer.")

    database_path = Path(db_path) if db_path else get_database_path()
    if not database_path.exists():
        return None

    with sqlite3.connect(database_path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT id, agent_id, title, content, category,
                   created_at, updated_at
            FROM knowledge
            WHERE id = ?
            """,
            (knowledge_id,)
        ).fetchone()
        return dict(row) if row else None


def search_knowledge(query, limit=50, category=None, db_path=None):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be blank.")

    query = query.strip()
    if len(query) > 100:
        raise ValueError("Search query cannot exceed 100 characters.")

    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("Limit must be a positive integer.")

    if category is not None:
        if not isinstance(category, str) or not category.strip():
            raise ValueError("Category cannot be blank.")
        category = category.strip().lower()

    database_path = Path(db_path) if db_path else get_database_path()
    if not database_path.exists():
        return []

    escaped_query = (
        query.replace("!", "!!")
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
    parameters = [pattern, pattern]

    if category is not None:
        sql += " AND category = ?"
        parameters.append(category)

    sql += " ORDER BY id DESC LIMIT ?"
    parameters.append(limit)

    with sqlite3.connect(database_path) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]


def update_knowledge(
    knowledge_id,
    agent_id,
    title,
    content,
    category="general",
    db_path=None
):
    if (
        not isinstance(knowledge_id, int)
        or isinstance(knowledge_id, bool)
        or knowledge_id < 1
    ):
        raise ValueError("Knowledge ID must be a positive integer.")

    database_path = Path(db_path) if db_path else get_database_path()
    if not database_path.exists():
        return False

    updated_at = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(database_path) as connection:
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
                title,
                content,
                category,
                updated_at,
                knowledge_id,
                agent_id
            )
        )
        connection.commit()
        return cursor.rowcount == 1


def delete_knowledge(knowledge_id, agent_id, db_path=None):
    if (
        not isinstance(knowledge_id, int)
        or isinstance(knowledge_id, bool)
        or knowledge_id < 1
    ):
        raise ValueError("Knowledge ID must be a positive integer.")

    database_path = Path(db_path) if db_path else get_database_path()
    if not database_path.exists():
        return False

    with sqlite3.connect(database_path) as connection:
        cursor = connection.execute(
            """
            DELETE FROM knowledge
            WHERE id = ? AND agent_id = ?
            """,
            (knowledge_id, agent_id)
        )
        connection.commit()
        return cursor.rowcount == 1
