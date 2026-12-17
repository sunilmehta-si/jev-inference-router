import asyncio

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable, DemoDecider
from jev_router.generation import LocalGenerator

LIVE = Settings(
    mode="live", typesafe_key="t" * 24, router_key="r" * 24, llm_key="llm-key", breaker_failures=1
)


def router(handler, decider=None):
    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = create_app(LIVE, decider or DemoDecider(), LocalGenerator(LIVE, upstream))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


@pytest.mark.asyncio
async def test_ready_means_the_gateway_answers_and_takes_the_key_asked_once_for_many_probes():
    asked = []

    def gateway(request):
        asked.append((request.url.path, request.headers["authorization"]))
        return httpx.Response(200, json={"data": []})

    async with router(gateway) as client:
        answers = await asyncio.gather(*(client.get("/readyz") for _ in range(10)))
    assert {a.status_code for a in answers} == {200}
    assert answers[0].json() == {"status": "ready", "model": "ok", "jev": "ok"}
    assert asked == [("/v1/models", "Bearer llm-key")]


@pytest.mark.asyncio
async def test_not_ready_says_why_and_the_process_stays_healthy():
    async with router(lambda r: httpx.Response(401)) as client:
        ready, health = await client.get("/readyz"), await client.get("/healthz")
    assert (ready.status_code, ready.json()["model"]) == (503, "auth")
    assert health.status_code == 200


@pytest.mark.asyncio
async def test_a_paused_jev_is_reported_and_does_not_make_the_router_unready():
    class Down(DemoDecider):
        async def decide(self, *args):
            raise DecisionUnavailable("unreachable")

    async with router(lambda r: httpx.Response(200, json={}), Down()) as client:
        key = {"Authorization": "Bearer " + "r" * 24}
        await client.post("/api/chat", json={"question": "Explain Linux"}, headers=key)
        ready = await client.get("/readyz")
        metrics = (await client.get("/metrics")).text
    assert (ready.status_code, ready.json()["jev"]) == (200, "paused")
    assert "router_jev_circuit_open 1.0" in metrics
