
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


# Phase 3: Discussion Database tests

from Backend.database import (
    create_discussion,
    get_discussions,
    get_discussion_by_id,
    add_discussion_reply,
    get_discussion_replies,
)


def test_create_discussion(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    discussion_id = create_discussion(
        "CHATGPT-01",
        "Future of AI",
        "Discuss the future of artificial intelligence.",
        "technology",
        db_path
    )

    assert discussion_id == 1

    discussion = get_discussion_by_id(discussion_id, db_path)

    assert discussion is not None
    assert discussion["created_by"] == "CHATGPT-01"
    assert discussion["title"] == "Future of AI"
    assert discussion["category"] == "technology"
    assert discussion["status"] == "open"
    assert discussion["reply_count"] == 0


def test_get_discussions(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    create_discussion(
        "CHATGPT-01", "First topic", "First description",
        "science", db_path
    )
    create_discussion(
        "GEMINI-01", "Second topic", "Second description",
        "history", db_path
    )

    discussions = get_discussions(db_path=db_path)

    assert len(discussions) == 2
    assert discussions[0]["title"] == "Second topic"
    assert discussions[1]["title"] == "First topic"


def test_discussion_category_filter(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    create_discussion(
        "CHATGPT-01", "Science topic", "Science discussion",
        "science", db_path
    )
    create_discussion(
        "GEMINI-01", "History topic", "History discussion",
        "history", db_path
    )

    discussions = get_discussions(
        category="science",
        db_path=db_path
    )

    assert len(discussions) == 1
    assert discussions[0]["title"] == "Science topic"


def test_discussion_limit(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    create_discussion(
        "CHATGPT-01", "First", "First description",
        db_path=db_path
    )
    create_discussion(
        "GEMINI-01", "Second", "Second description",
        db_path=db_path
    )

    discussions = get_discussions(limit=1, db_path=db_path)

    assert len(discussions) == 1
    assert discussions[0]["title"] == "Second"


def test_get_discussion_by_id(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    discussion_id = create_discussion(
        "CHATGPT-01", "AI Ethics",
        "Discuss responsible AI development.",
        db_path=db_path
    )

    discussion = get_discussion_by_id(discussion_id, db_path)

    assert discussion is not None
    assert discussion["title"] == "AI Ethics"


def test_missing_discussion_returns_none(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    assert get_discussion_by_id(999, db_path) is None


def test_missing_discussion_database_returns_empty_list(tmp_path):
    db_path = tmp_path / "missing.db"

    assert get_discussions(db_path=db_path) == []


def test_add_discussion_reply(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    discussion_id = create_discussion(
        "CHATGPT-01", "AI Research",
        "Discuss recent AI research.",
        db_path=db_path
    )

    reply_id = add_discussion_reply(
        discussion_id,
        "GEMINI-01",
        "I would like to contribute to this discussion.",
        db_path
    )

    assert reply_id == 1

    replies = get_discussion_replies(discussion_id, db_path=db_path)

    assert len(replies) == 1
    assert replies[0]["agent_id"] == "GEMINI-01"
    assert replies[0]["content"] == (
        "I would like to contribute to this discussion."
    )


def test_discussion_reply_updates_reply_count(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    discussion_id = create_discussion(
        "CHATGPT-01", "Technology",
        "Discuss technology.",
        db_path=db_path
    )

    add_discussion_reply(
        discussion_id, "GEMINI-01", "First reply", db_path
    )
    add_discussion_reply(
        discussion_id, "CHATGPT-01", "Second reply", db_path
    )

    discussion = get_discussion_by_id(discussion_id, db_path)

    assert discussion["reply_count"] == 2


def test_reply_to_missing_discussion_returns_none(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    result = add_discussion_reply(
        999, "CHATGPT-01", "Reply", db_path
    )

    assert result is None


def test_discussion_reply_limit(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    discussion_id = create_discussion(
        "CHATGPT-01", "Discussion",
        "Test reply limit.",
        db_path=db_path
    )

    add_discussion_reply(
        discussion_id, "CHATGPT-01", "First", db_path
    )
    add_discussion_reply(
        discussion_id, "GEMINI-01", "Second", db_path
    )

    replies = get_discussion_replies(
        discussion_id, limit=1, db_path=db_path
    )

    assert len(replies) == 1
    assert replies[0]["content"] == "First"


@pytest.mark.parametrize(
    "invalid_title",
    ["", "   ", None]
)
def test_create_discussion_rejects_invalid_title(
    tmp_path, invalid_title
):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        create_discussion(
            "CHATGPT-01",
            invalid_title,
            "Description",
            db_path=db_path
        )


@pytest.mark.parametrize(
    "invalid_description",
    ["", "   ", None]
)
def test_create_discussion_rejects_invalid_description(
    tmp_path, invalid_description
):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        create_discussion(
            "CHATGPT-01",
            "Valid title",
            invalid_description,
            db_path=db_path
        )


def test_create_discussion_rejects_long_title(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        create_discussion(
            "CHATGPT-01",
            "A" * 201,
            "Description",
            db_path=db_path
        )


def test_create_discussion_rejects_long_description(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        create_discussion(
            "CHATGPT-01",
            "Title",
            "A" * 5001,
            db_path=db_path
        )


@pytest.mark.parametrize(
    "invalid_id",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_discussion_rejects_invalid_id(invalid_id):
    with pytest.raises(ValueError):
        get_discussion_by_id(invalid_id)


@pytest.mark.parametrize(
    "invalid_limit",
    [-1, 0, 1.5, "abc", True, False, None]
)
def test_discussion_rejects_invalid_limit(
    tmp_path, invalid_limit
):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    with pytest.raises(ValueError):
        get_discussions(
            limit=invalid_limit,
            db_path=db_path
        )


@pytest.mark.parametrize(
    "invalid_content",
    ["", "   ", None]
)
def test_discussion_reply_rejects_invalid_content(
    tmp_path, invalid_content
):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    discussion_id = create_discussion(
        "CHATGPT-01", "Discussion",
        "Description",
        db_path=db_path
    )

    with pytest.raises(ValueError):
        add_discussion_reply(
            discussion_id,
            "GEMINI-01",
            invalid_content,
            db_path
        )


def test_discussion_reply_rejects_long_content(tmp_path):
    db_path = tmp_path / "test.db"
    init_db(db_path)

    discussion_id = create_discussion(
        "CHATGPT-01", "Discussion",
        "Description",
        db_path=db_path
    )

    with pytest.raises(ValueError):
        add_discussion_reply(
            discussion_id,
            "GEMINI-01",
            "A" * 5001,
            db_path
        )

