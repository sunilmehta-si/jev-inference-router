import logging
import time
from types import SimpleNamespace

import httpx2
import pytest

from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable, JevDecider
from jev_router.guards import Breaker
from jev_router.metrics import Metrics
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


@pytest.mark.asyncio
async def test_the_sdk_logs_no_question_where_everything_is_logged(caplog):
    """The SDK logs each request and response whole at DEBUG, and follows the root logger unless
    it has a level of its own. The router set TYPESAFE_LOG_LEVEL=off to prevent that, but the SDK
    reads the variable once, at its import, which is before the router sets it or reads .env."""
    caplog.set_level(logging.DEBUG)
    decider, calls = upstream(
        httpx2.Response(500, text="what Jev answered"), httpx2.Response(200, json=ANSWER)
    )
    await decider.decide("Explain Linux", [])
    await decider.close()
    assert len(calls) == 2
    assert "Explain Linux" not in caplog.text and "what Jev answered" not in caplog.text
    assert not [record for record in caplog.records if record.name.startswith("typesafe_sdk")]


def test_an_unknown_cost_is_not_zero():
    assert cost_usd(None) is None and cost_usd(0) == 0
    # The published cost of the 48 recorded calls.
    assert round(cost_usd(25417 * 2), 8) == 0.00213503


def refuse(request):
    raise httpx2.ConnectError("no route to secret-host")


def stall(request):
    raise httpx2.ReadTimeout("slow")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("network", "reason"),
    [
        (lambda r: httpx2.Response(401, json={"error": "key secret"}), "auth"),
        (lambda r: httpx2.Response(403), "auth"),
        (lambda r: httpx2.Response(429), "rate_limited"),
        (lambda r: httpx2.Response(408, text="secret stack"), "timeout"),
        (lambda r: httpx2.Response(500, text="secret stack"), "upstream_error"),
        (lambda r: httpx2.Response(422, json={"error": "secret"}), "rejected"),
        (lambda r: httpx2.Response(200, text="not json"), "invalid_response"),
        (lambda r: httpx2.Response(200, json={"answers": {}}), "invalid_response"),
        # A distribution the router does not accept: the choice is not the most likely option.
        (
            lambda r: httpx2.Response(
                200,
                json=ANSWER
                | {
                    "answers": ANSWER["answers"]
                    | {"route": ANSWER["answers"]["route"] | {"choice": "clarify"}}
                },
            ),
            "invalid_response",
        ),
        (refuse, "unreachable"),
        (stall, "timeout"),
    ],
)
async def test_every_jev_failure_has_a_reason_and_keeps_the_details_out(network, reason):
    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    decider = JevDecider(settings, transport=httpx2.MockTransport(network))
    with pytest.raises(DecisionUnavailable) as failure:
        await decider.decide("Explain Linux", [])
    assert failure.value.reason == reason and reason in DecisionUnavailable.REASONS
    assert "secret" not in str(failure.value)
    await decider.close()


@pytest.mark.asyncio
async def test_an_outage_of_408s_opens_the_circuit():
    """Each was `rejected`, a failure about one question, and closed the circuit again."""
    decider, calls = upstream(*[httpx2.Response(408, headers={"retry-after-ms": "0"})] * 20)
    breaker = Breaker(decider, Metrics(), failures=2)
    reasons = []
    for _ in range(3):
        with pytest.raises(DecisionUnavailable) as failure:
            await breaker.decide("Explain Linux", [])
        reasons.append(failure.value.reason)
    assert reasons == ["timeout", "timeout", "circuit_open"]
    assert len(calls) == 4, "the SDK tries each of the two questions twice"
    await breaker.close()
