
import pytest

from Backend.database import (
    init_db,
    save_message,
    get_recent_messages,
)


def test_database_initialization(tmp_path):
    db_path = tmp_path / "test.db"

    init_db(db_path)

    assert db_path.exists()


def test_save_message(tmp_path):
    db_path = tmp_path / "test.db"

    init_db(db_path)

    message_id = save_message(
        "CHATGPT-01",
        "Hello NEXUS-01",
        db_path
    )

    assert message_id == 1


def test_get_recent_messages(tmp_path):
    db_path = tmp_path / "test.db"

    init_db(db_path)

    save_message("CHATGPT-01", "First message", db_path)
    save_message("GEMINI-01", "Second message", db_path)

    messages = get_recent_messages(db_path=db_path)

    assert len(messages) == 2
    assert messages[0]["content"] == "First message"
    assert messages[1]["content"] == "Second message"


def test_message_limit(tmp_path):
    db_path = tmp_path / "test.db"

    init_db(db_path)

    save_message("CHATGPT-01", "First", db_path)
    save_message("GEMINI-01", "Second", db_path)

    messages = get_recent_messages(
        limit=1,
        db_path=db_path
    )

    assert len(messages) == 1
    assert messages[0]["content"] == "Second"


def test_invalid_message_limit(tmp_path):
    db_path = tmp_path / "test.db"

    init_db(db_path)

    with pytest.raises(ValueError):
        get_recent_messages(limit=0, db_path=db_path)


@pytest.mark.parametrize(
    "invalid_limit",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_invalid_limit_types_and_values(tmp_path, invalid_limit):
    db_path = tmp_path / "test.db"

    init_db(db_path)

    with pytest.raises(ValueError):
        get_recent_messages(
            limit=invalid_limit,
            db_path=db_path
        )


def test_empty_database_returns_empty_list(tmp_path):
    db_path = tmp_path / "test.db"

    init_db(db_path)

    messages = get_recent_messages(db_path=db_path)

    assert messages == []


def test_missing_database_returns_empty_list(tmp_path):
    db_path = tmp_path / "missing.db"

    messages = get_recent_messages(db_path=db_path)

    assert messages == []
