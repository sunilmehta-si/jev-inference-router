import time
from types import SimpleNamespace

import httpx2
import pytest

from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable, JevDecider
from jev_router.pricing import cost_usd


class StubClient:
    def __init__(self, missing=False):
        self.missing = missing
        self.closed = False

    async def system_one(self, state, questions):
        assert state["question"] == "Explain Linux"
        assert "relevance_0" in questions
        return SimpleNamespace(
            choices={}
            if self.missing
            else {
                "route": SimpleNamespace(
                    choice="local_llm",
                    probabilities={"local_llm": 1, "retrieve": 0, "clarify": 0},
                    confidence=1,
                )
            },
            nouls={"needs_context": SimpleNamespace(noul=0.1)},
            scores={"relevance_0": SimpleNamespace(score=0.2)},
            usage=SimpleNamespace(input_tokens=400),
            model="jev-1.13.0",
        )

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_sdk_response_mapping_and_close():
    client = StubClient()
    decider = JevDecider(Settings(), client)
    result = await decider.decide("Explain Linux", [{"id": "source", "text": "Text"}])
    assert result.relevance == {"source": 0.2}
    assert result.input_tokens == 400 and result.source == "jev"
    await decider.close()
    assert client.closed


@pytest.mark.asyncio
async def test_missing_sdk_answer_fails_closed():
    decider = JevDecider(Settings(), StubClient(missing=True))
    with pytest.raises(DecisionUnavailable):
        await decider.decide("Explain Linux", [{"id": "source", "text": "Text"}])


def upstream(*answers):
    """The real SDK client over a fake network that gives these answers in turn."""
    calls, answers = [], list(answers)

    def handler(request):
        calls.append(request)
        return answers.pop(0)

    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    return JevDecider(settings, transport=httpx2.MockTransport(handler)), calls


ANSWER = {
    "model": "jev-1.13.0",
    "usage": {"input_tokens": 400, "output_tokens": 0},
    "answers": {
        "route": {
            "type": "choice",
            "choice": "local_llm",
            "probabilities": {"local_llm": 0.9, "retrieve": 0.06, "clarify": 0.04},
            "confidence": 0.8,
        },
        "needs_context": {"type": "noul", "noul": 0.1},
    },
}


@pytest.mark.asyncio
async def test_a_short_retry_after_is_honoured_once():
    decider, calls = upstream(
        httpx2.Response(503, headers={"retry-after-ms": "10"}), httpx2.Response(200, json=ANSWER)
    )
    assert (await decider.decide("Explain Linux", [])).confidence == 0.8
    assert len(calls) == 2
    await decider.close()


@pytest.mark.asyncio
async def test_a_retry_after_past_the_deadline_fails_at_once():
    decider, calls = upstream(httpx2.Response(429, headers={"retry-after": "20"}))
    start = time.perf_counter()
    with pytest.raises(DecisionUnavailable):
        await decider.decide("Explain Linux", [])
    assert time.perf_counter() - start < 1 and len(calls) == 1
    await decider.close()


@pytest.mark.asyncio
async def test_a_decision_without_reported_usage_is_still_a_decision():
    decider, _ = upstream(httpx2.Response(200, json=ANSWER | {"usage": {}}))
    decision = await decider.decide("Explain Linux", [])
    assert decision.selected_route == "local_llm" and decision.input_tokens is None
    await decider.close()


def test_an_unknown_cost_is_not_zero():
    assert cost_usd(None) is None and cost_usd(0) == 0
    # The published cost of the 48 recorded calls.
    assert round(cost_usd(25417 * 2), 8) == 0.00213503
