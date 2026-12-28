from Backend.research import build_task_plan, should_search_web, verify_reply
from Backend.autonomy import _build_local_evidence_answer


def test_planner_returns_actionable_steps():
    plan = build_task_plan("Compare the best approaches")
    assert len(plan) == 3
    assert "criteria" in plan[0].lower()


def test_search_skips_greetings_and_arithmetic():
    assert should_search_web("Hello!") is False
    assert should_search_web("25 * 4") is False
    assert should_search_web("How are you?") is False


def test_verifier_reports_missing_citations():
    result = verify_reply("A short answer.", [{"title": "A", "url": "https://example.com"}])
    assert result["passed"] is False
    assert result["checks"]["web_citations_present"] is False



def test_search_includes_short_factual_questions():
    assert should_search_web("What is AI?") is True
    assert should_search_web("Hello!") is False


def test_local_ai_definition_answers_the_question_first():
    answer = _build_local_evidence_answer("What is AI?", [], "en")
    assert "Artificial intelligence" in answer
    assert "discussion#" not in answer
    assert "Direct answer" in answer
    assert "recommendation" in answer.lower()


def test_local_fallback_does_not_present_unrelated_memory_as_an_answer():
    from Backend.autonomy import _build_local_chat_reply

    reply = _build_local_chat_reply(
        prompt="What is artificial intelligence?",
        model_id="COUNCIL",
        selected_agent=None,
        sources=[],
        meta={"counts": {"knowledge": 0, "discussions": 0, "messages": 0, "decisions": 0}, "latest_generation": 1},
        agent_thoughts=[],
        history=[],
        lang="en",
    )
    assert "don't have enough" in reply.lower()
    assert "discussion#" not in reply.lower()


def test_provider_preferences_preserve_api_keys_and_update_env_atomically(tmp_path, monkeypatch):
    from Backend.providers import save_provider_preferences, provider_status

    monkeypatch.setenv("NEXUS_AI_PROVIDER", "auto")
    monkeypatch.setenv("NEXUS_AI_FALLBACK_ENABLED", "true")
    monkeypatch.setenv("NEXUS_ENABLE_EXTERNAL_LLM", "false")
    env_file = tmp_path / ".env"
    env_file.write_text("OPENAI_API_KEY=keep-this-secret\nCUSTOM_SETTING=keep-me\n", encoding="utf-8")
    save_provider_preferences(
        env_file, "gemini", True, "gpt-test", "gemini-test", "claude-test"
    )
    content = env_file.read_text(encoding="utf-8")
    assert "OPENAI_API_KEY=keep-this-secret" in content
    assert "CUSTOM_SETTING=keep-me" in content
    assert "NEXUS_AI_PROVIDER=gemini" in content
    assert "NEXUS_AI_FALLBACK_ENABLED=true" in content
    assert provider_status()["selected_provider"] == "gemini"


def test_provider_response_extractors():
    from Backend.providers import _extract_openai, _extract_gemini

    assert _extract_openai({"output_text": "hello"}) == "hello"
    assert _extract_gemini({"candidates": [{"content": {"parts": [{"text": "नमस्ते"}]}}]}) == "नमस्ते"


def test_provider_status_never_returns_api_key_values(monkeypatch):
    from Backend.providers import provider_status

    monkeypatch.setenv("OPENAI_API_KEY", "do-not-expose")
    status = provider_status()
    assert status["providers"]["openai"]["configured"] is True
    assert "do-not-expose" not in repr(status)



def test_provider_error_messages_are_sanitized():
    from Backend.providers import _safe_provider_error

    class FakeResponse:
        status_code = 401

    class FakeHTTPError(Exception):
        response = FakeResponse()

    message = _safe_provider_error(FakeHTTPError("secret-token-must-not-appear"))
    assert "Authentication rejected" in message
    assert "secret-token" not in message


def test_provider_error_classifies_quota_and_timeout():
    from Backend.providers import _safe_provider_error

    class FakeResponse:
        status_code = 429

    class FakeRateLimit(Exception):
        response = FakeResponse()

    assert "quota" in _safe_provider_error(FakeRateLimit()).lower()

    class ReadTimeout(Exception):
        pass

    assert "timed out" in _safe_provider_error(ReadTimeout()).lower()



def test_duckduckgo_parser_extracts_standard_and_lite_results():
    from Backend.research import _parse_search_page

    standard = """
    <a class="result__a" href="https://example.com/a">Example result</a>
    <a class="result__snippet">Useful summary</a>
    """
    results = _parse_search_page(standard, 5)
    assert results[0]["title"] == "Example result"
    assert results[0]["url"] == "https://example.com/a"

    lite = """
    <a class="result-link" href="https://example.org/b">Lite result</a>
    <td class="result-snippet">Lite summary</td>
    """
    results = _parse_search_page(lite, 5)
    assert results[0]["title"] == "Lite result"
    assert results[0]["snippet"] == "Lite summary"


def test_search_intent_patterns_still_work():
    assert should_search_web("What is AI?") is True
    assert should_search_web("latest technology news") is True
    assert should_search_web("Hello!") is False



def test_provider_preferences_normalize_external_llm_flag(tmp_path, monkeypatch):
    from Backend.providers import save_provider_preferences

    env_file = tmp_path / ".env"
    env_file.write_text(
        "NEXUS_ENABLE_EXTERNAL_LLM=false\n"
        "NEXUS_ENABLE_EXTERNAL_LLM=false\n"
        "OPENAI_API_KEY=private-key-placeholder\n",
        encoding="utf-8",
    )
    save_provider_preferences(
        env_file, "openai", True, "gpt-4o-mini", "gemini-2.5-flash", "claude-sonnet-4-5"
    )
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines.count("NEXUS_ENABLE_EXTERNAL_LLM=true") == 1
    assert not any(line == "NEXUS_ENABLE_EXTERNAL_LLM=false" for line in lines)



def test_provider_credentials_can_be_saved_and_deleted_without_exposure(tmp_path, monkeypatch):
    from Backend.providers import (
        delete_provider_credential,
        provider_status,
        save_provider_credential,
    )

    env_file = tmp_path / ".env"
    env_file.write_text("CUSTOM_SETTING=keep-me\\n", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    save_provider_credential(env_file, "openai", "sk-test-secret-value")
    saved = env_file.read_text(encoding="utf-8")
    assert "OPENAI_API_KEY=sk-test-secret-value" in saved
    assert "CUSTOM_SETTING=keep-me" in saved
    assert provider_status()["providers"]["openai"]["configured"] is True
    assert "sk-test-secret-value" not in repr(provider_status())

    delete_provider_credential(env_file, "openai")
    assert "OPENAI_API_KEY=" in env_file.read_text(encoding="utf-8")
    assert provider_status()["providers"]["openai"]["configured"] is False
    assert "sk-test-secret-value" not in env_file.read_text(encoding="utf-8")


def test_provider_credentials_reject_placeholders_and_unknown_provider(tmp_path):
    import pytest
    from Backend.providers import save_provider_credential

    with pytest.raises(ValueError):
        save_provider_credential(tmp_path / ".env", "gemini", "YOUR_ACTUAL_API_KEY")
    with pytest.raises(ValueError):
        save_provider_credential(tmp_path / ".env", "unknown", "some-key")
