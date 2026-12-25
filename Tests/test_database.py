
import pytest

from Backend.database import (
    init_db,
    save_message,
    get_recent_messages,
    save_knowledge,
    get_knowledge_items,
    get_knowledge_by_id,
    search_knowledge,
    update_knowledge,
    delete_knowledge,
)


def test_database_initialization(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)
    assert db_path.exists()


def test_save_message(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    message_id = save_message(
        "CHATGPT-01", "Hello NEXUS-01", db_path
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

    messages = get_recent_messages(limit=1, db_path=db_path)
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
        get_recent_messages(limit=invalid_limit, db_path=db_path)


def test_empty_database_returns_empty_list(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)
    assert get_recent_messages(db_path=db_path) == []


def test_missing_database_returns_empty_list(tmp_path):
    db_path = tmp_path / "missing.db"
    assert get_recent_messages(db_path=db_path) == []


# Shared Knowledge Storage database tests

def test_save_knowledge(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    knowledge_id = save_knowledge(
        agent_id="CHATGPT-01",
        title="Python Basics",
        content="Python is a programming language.",
        category="programming",
        db_path=db_path
    )
    assert knowledge_id == 1


def test_get_knowledge_by_id(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    knowledge_id = save_knowledge(
        "CHATGPT-01", "Test Knowledge", "Test content",
        "general", db_path
    )

    item = get_knowledge_by_id(knowledge_id, db_path)
    assert item is not None
    assert item["title"] == "Test Knowledge"
    assert item["agent_id"] == "CHATGPT-01"


def test_get_knowledge_items(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge(
        "CHATGPT-01", "First", "First content", "science", db_path
    )
    save_knowledge(
        "GEMINI-01", "Second", "Second content", "history", db_path
    )

    items = get_knowledge_items(db_path=db_path)
    assert len(items) == 2
    assert items[0]["title"] == "Second"
    assert items[1]["title"] == "First"


def test_knowledge_category_filter(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge(
        "CHATGPT-01", "Science Note", "Science content",
        "science", db_path
    )
    save_knowledge(
        "GEMINI-01", "History Note", "History content",
        "history", db_path
    )

    items = get_knowledge_items(category="science", db_path=db_path)
    assert len(items) == 1
    assert items[0]["title"] == "Science Note"


def test_knowledge_limit(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge("CHATGPT-01", "First", "One", "general", db_path)
    save_knowledge("GEMINI-01", "Second", "Two", "general", db_path)

    items = get_knowledge_items(limit=1, db_path=db_path)
    assert len(items) == 1
    assert items[0]["title"] == "Second"


def test_missing_knowledge_returns_none(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)
    assert get_knowledge_by_id(999, db_path) is None


def test_missing_knowledge_database_returns_empty_list(tmp_path):
    db_path = tmp_path / "missing.db"
    assert get_knowledge_items(db_path=db_path) == []


@pytest.mark.parametrize(
    "invalid_limit",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_invalid_knowledge_limit(tmp_path, invalid_limit):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        get_knowledge_items(limit=invalid_limit, db_path=db_path)


@pytest.mark.parametrize(
    "invalid_id",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_invalid_knowledge_id(invalid_id):
    with pytest.raises(ValueError):
        get_knowledge_by_id(invalid_id)


# Knowledge Search Engine database tests

def test_search_knowledge_by_title(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge(
        "CHATGPT-01", "Python Basics",
        "A beginner programming note.", "programming", db_path
    )

    results = search_knowledge("python", db_path=db_path)

    assert len(results) == 1
    assert results[0]["title"] == "Python Basics"


def test_search_knowledge_by_content_case_insensitive(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge(
        "GEMINI-01", "General Note",
        "Artificial Intelligence is useful.", "science", db_path
    )

    results = search_knowledge("ARTIFICIAL intelligence", db_path=db_path)

    assert len(results) == 1
    assert results[0]["agent_id"] == "GEMINI-01"


def test_search_knowledge_category_filter(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge(
        "CHATGPT-01", "Python Guide",
        "Python programming guide.", "programming", db_path
    )
    save_knowledge(
        "GEMINI-01", "Python Science",
        "Python science note.", "science", db_path
    )

    results = search_knowledge(
        "python", category="science", db_path=db_path
    )

    assert len(results) == 1
    assert results[0]["category"] == "science"


def test_search_knowledge_limit(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge("CHATGPT-01", "Python One", "Python note one", db_path=db_path)
    save_knowledge("GEMINI-01", "Python Two", "Python note two", db_path=db_path)

    results = search_knowledge("python", limit=1, db_path=db_path)

    assert len(results) == 1
    assert results[0]["title"] == "Python Two"


def test_search_knowledge_no_results(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge(
        "CHATGPT-01", "History", "Ancient history.",
        "history", db_path
    )

    assert search_knowledge("quantum", db_path=db_path) == []


def test_search_knowledge_treats_wildcards_literally(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    save_knowledge(
        "CHATGPT-01", "100% Complete",
        "A completed task.", "general", db_path
    )
    save_knowledge(
        "GEMINI-01", "100 Percent",
        "A different task.", "general", db_path
    )

    results = search_knowledge("%", db_path=db_path)

    assert len(results) == 1
    assert results[0]["title"] == "100% Complete"


def test_search_knowledge_missing_database(tmp_path):
    db_path = tmp_path / "missing.db"
    assert search_knowledge("python", db_path=db_path) == []


@pytest.mark.parametrize(
    "invalid_query",
    ["", "   ", None, 123]
)
def test_search_knowledge_rejects_invalid_query(
    tmp_path, invalid_query
):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        search_knowledge(invalid_query, db_path=db_path)


def test_search_knowledge_rejects_long_query(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        search_knowledge("a" * 101, db_path=db_path)


@pytest.mark.parametrize(
    "invalid_limit",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_search_knowledge_rejects_invalid_limit(
    tmp_path, invalid_limit
):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        search_knowledge(
            "python", limit=invalid_limit, db_path=db_path
        )


def test_search_knowledge_rejects_blank_category(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        search_knowledge(
            "python", category="   ", db_path=db_path
        )


# Knowledge Update database tests

def test_owner_can_update_knowledge(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    knowledge_id = save_knowledge(
        "CHATGPT-01", "Old Title", "Old content",
        "general", db_path
    )
    original = get_knowledge_by_id(knowledge_id, db_path)

    result = update_knowledge(
        knowledge_id, "CHATGPT-01",
        "New Title", "New content", "science", db_path
    )

    updated = get_knowledge_by_id(knowledge_id, db_path)

    assert result is True
    assert updated["title"] == "New Title"
    assert updated["content"] == "New content"
    assert updated["category"] == "science"
    assert updated["agent_id"] == "CHATGPT-01"
    assert updated["created_at"] == original["created_at"]
    assert updated["updated_at"] >= original["updated_at"]


def test_other_agent_cannot_update_knowledge(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    knowledge_id = save_knowledge(
        "CHATGPT-01", "Original", "Original content",
        "general", db_path
    )

    result = update_knowledge(
        knowledge_id, "GEMINI-01",
        "Changed", "Changed content", "science", db_path
    )

    item = get_knowledge_by_id(knowledge_id, db_path)

    assert result is False
    assert item["title"] == "Original"
    assert item["content"] == "Original content"


def test_update_missing_knowledge_returns_false(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    assert update_knowledge(
        999, "CHATGPT-01", "Title", "Content",
        "general", db_path
    ) is False


def test_update_missing_database_returns_false(tmp_path):
    db_path = tmp_path / "missing.db"

    assert update_knowledge(
        1, "CHATGPT-01", "Title", "Content",
        "general", db_path
    ) is False


@pytest.mark.parametrize(
    "invalid_id",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_update_rejects_invalid_knowledge_id(invalid_id):
    with pytest.raises(ValueError):
        update_knowledge(
            invalid_id, "CHATGPT-01",
            "Title", "Content", "general"
        )


# Knowledge Delete database tests

def test_owner_can_delete_knowledge(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    knowledge_id = save_knowledge(
        "CHATGPT-01", "Delete Me", "Delete this content",
        "general", db_path
    )

    result = delete_knowledge(
        knowledge_id, "CHATGPT-01", db_path
    )

    assert result is True
    assert get_knowledge_by_id(knowledge_id, db_path) is None


def test_other_agent_cannot_delete_knowledge(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    knowledge_id = save_knowledge(
        "CHATGPT-01", "Keep Me", "Keep this content",
        "general", db_path
    )

    result = delete_knowledge(
        knowledge_id, "GEMINI-01", db_path
    )

    assert result is False
    assert get_knowledge_by_id(knowledge_id, db_path) is not None


def test_delete_missing_knowledge_returns_false(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    assert delete_knowledge(
        999, "CHATGPT-01", db_path
    ) is False


def test_delete_missing_database_returns_false(tmp_path):
    db_path = tmp_path / "missing.db"

    assert delete_knowledge(
        1, "CHATGPT-01", db_path
    ) is False


@pytest.mark.parametrize(
    "invalid_id",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_delete_rejects_invalid_knowledge_id(invalid_id):
    with pytest.raises(ValueError):
        delete_knowledge(invalid_id, "CHATGPT-01")
