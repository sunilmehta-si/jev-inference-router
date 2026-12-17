import pytest

from jev_router.config import Settings
from jev_router.models import Decision
from jev_router.policy import Policy

DOCS = [{"id": "a.md", "text": "A"}, {"id": "b.md", "text": "B"}]


def decision(route="local_llm", **values):
    probabilities = {"local_llm": 0.0, "retrieve": 0.0, "clarify": 0.0} | {route: 1.0}
    base = dict(selected_route=route, probabilities=probabilities, confidence=1, needs_context=0)
    return Decision(**(base | {"model": "test"} | values))


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (decision(), ("local_llm", "accepted", [])),
        (decision("clarify"), ("clarify", "accepted", [])),
        # Each limit at its edge and just past it.
        (decision(confidence=0.65), ("local_llm", "accepted", [])),
        (decision(confidence=0.649), ("clarify", "low_confidence", [])),
        (decision(needs_context=0.649), ("local_llm", "accepted", [])),
        (decision(needs_context=0.65), ("clarify", "needs_context", [])),
        (decision("retrieve"), ("clarify", "no_relevant_document", [])),
        (decision("retrieve", relevance={"a.md": 1.19}), ("clarify", "no_relevant_document", [])),
        (decision("retrieve", relevance={"b.md": 1.2}), ("retrieve", "accepted", [DOCS[1]])),
        # A score for a document that was never offered selects nothing.
        (decision("retrieve", relevance={"z.md": 2}), ("clarify", "no_relevant_document", [])),
    ],
)
def test_the_policy(given, expected):
    assert Policy().apply(given, DOCS) == expected


def test_the_three_limits_come_from_the_settings():
    policy = Policy.of(Settings(confidence_min=0.5, needs_context_max=0.9, relevance_min=0.8))
    assert policy == Policy(confidence_min=0.5, needs_context_max=0.9, relevance_min=0.8)
    assert Policy.of(Settings()) == Policy(), "both sets of defaults are the same"
