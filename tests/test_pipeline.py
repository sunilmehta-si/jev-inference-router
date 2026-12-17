import pytest

from jev_router.config import Settings
from jev_router.decision import DemoDecider
from jev_router.generation import DemoGenerator
from jev_router.metrics import Metrics
from jev_router.models import Decision
from jev_router.pipeline import CLARIFY, Pipeline


def decision(route="local_llm", **values):
    probabilities = {"local_llm": 0.0, "retrieve": 0.0, "clarify": 0.0} | {route: 1.0}
    base = dict(selected_route=route, probabilities=probabilities, confidence=1, needs_context=0)
    return Decision(**(base | {"model": "jev-test"} | values))


class Decider(DemoDecider):
    """Gives one decision, or raises one exception, and counts how often it was asked."""

    def __init__(self, result):
        self.result, self.calls = result, 0

    async def decide(self, question, documents, reverse=False):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def pipeline(result, **settings):
    return Pipeline(Settings(**settings), Decider(result), DemoGenerator(), Metrics())


@pytest.mark.asyncio
async def test_a_clarification_asks_for_what_is_missing():
    unsure = await pipeline(decision(confidence=0.4)).plan("Explain Linux")
    vague = await pipeline(decision(needs_context=0.9)).plan("Explain Linux")
    no_document = await pipeline(decision("retrieve")).plan("How do I set up this router?")
    texts = [unsure.text, vague.text, no_document.text]
    assert vague.text == CLARIFY and len(set(texts)) == 3
    assert "what kind of question" in unsure.text and "none of its documents" in no_document.text
