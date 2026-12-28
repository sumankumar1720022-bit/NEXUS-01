from Backend.research import build_task_plan, should_search_web, verify_reply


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
