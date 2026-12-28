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
