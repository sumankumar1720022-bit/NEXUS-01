

def test_local_evidence_answer_handles_simple_introduction():
    from Backend.autonomy import _build_local_evidence_answer

    answer = _build_local_evidence_answer("I am hari", [], "en")
    assert "Hi Hari" in answer
    assert "Relevant records" not in answer


def test_local_evidence_answer_handles_greeting():
    from Backend.autonomy import _build_local_evidence_answer

    answer = _build_local_evidence_answer("Hello!", [], "en")
    assert "Hello!" in answer
    assert "Relevant records" not in answer
