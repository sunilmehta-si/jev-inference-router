import json
from pathlib import Path

from jev_router.retrieval import Knowledge

ROOT = Path(__file__).resolve().parents[1]


def test_the_document_about_the_subject_comes_first():
    search = Knowledge().search
    assert search("Where do I copy .env.example for the gateway?")[0]["id"] == "setup.md"
    assert search("confidence threshold for a route")[0]["id"] == "routing.md"
    assert search("active requests allowed per minute")[0]["id"] == "operations.md"


def test_a_recorded_live_question_still_gets_the_documents_it_had():
    """evaluations/end-to-end.json lists the sources of this question on 6 October."""
    recorded = json.loads((ROOT / "evaluations/end-to-end.json").read_text())
    case = next(c for c in recorded if c["route"] == "retrieve")
    found = [r["id"] for r in Knowledge().search(case["question"])]
    assert found[: len(case["sources"])] == case["sources"]


def test_a_question_that_shares_no_word_with_the_documents_finds_none():
    assert Knowledge().search("zebra savanna") == []
    assert Knowledge().search("???") == []


def test_the_limit_and_the_order():
    results = Knowledge().search("router jev qwen", limit=2)
    scores = [r["lexical_score"] for r in results]
    assert len(results) == 2 and scores == sorted(scores, reverse=True)


def test_searching_does_not_change_the_index():
    knowledge = Knowledge()
    before = {name: dict(words) for name, words in knowledge.index.items()}
    knowledge.search("zebra router")
    assert {name: dict(words) for name, words in knowledge.index.items()} == before
