import asyncio

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable, DemoDecider
from jev_router.generation import DemoGenerator, LocalGenerator
from jev_router.models import Decision


def decision(**overrides):
    values = dict(
        selected_route="local_llm",
        probabilities={"local_llm": 1, "retrieve": 0, "clarify": 0},
        confidence=1,
        needs_context=0,
        model="test",
        source="demo",
    )
    return Decision(**(values | overrides))


@pytest.mark.parametrize(
    "probabilities",
    [
        {"local_llm": 0.9, "retrieve": 0.9, "clarify": 0},
        {"local_llm": float("nan"), "retrieve": 0, "clarify": 0},
        {"local_llm": 1, "unknown": 0},
    ],
)
def test_invalid_upstream_distribution(probabilities):
    with pytest.raises(ValueError):
        decision(probabilities=probabilities)


@pytest.mark.asyncio
async def test_public_configuration_has_no_secrets_and_auth_required():
    app = create_app(
        Settings(mode="live", typesafe_key="secret-typesafe", router_key="private-router"),
        DemoDecider(),
        DemoGenerator(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.get("/api/config")
        assert "secret-typesafe" not in response.text and "private-router" not in response.text
        assert (await client.post("/api/chat", json={"question": "hello"})).status_code == 401
        response = await client.post(
            "/api/chat",
            json={"question": "Explain Linux"},
            headers={"Authorization": "Bearer private-router"},
        )
        assert response.status_code == 200


@pytest.mark.asyncio
async def test_demo_routes_and_limits():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(create_app(Settings())), base_url="http://test"
    ) as client:
        response = (
            await client.post(
                "/api/chat", json={"question": "What is the router output token limit?"}
            )
        ).json()
        assert response["route"] == "configuration" and response["decision"] is None
        response = (
            await client.post("/api/chat", json={"question": "How do I set up this router?"})
        ).json()
        assert response["route"] == "retrieve" and response["decision"]["source"] == "demo"
        assert response["sources"]
        assert (await client.post("/api/chat", json={"question": " "})).status_code == 422
        assert (
            await client.post("/api/chat", json={"question": "hi", "max_tokens": 513})
        ).status_code == 422
        assert (await client.post("/api/chat", content=b"x" * 17000)).status_code == 413
        for _ in range(28):
            await client.post("/api/chat", json={"question": "hello"})
        assert (await client.post("/api/chat", json={"question": "hello"})).status_code == 429
        metrics = (await client.get("/metrics")).text
        assert "router_requests_total" in metrics and "How do I" not in metrics


class Unavailable(DemoDecider):
    async def decide(self, *args):
        raise DecisionUnavailable("auth")


@pytest.mark.asyncio
async def test_upstream_failure_is_sanitized():
    app = create_app(Settings(), Unavailable(), DemoGenerator())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post("/api/chat", json={"question": "Explain Linux"})
        assert response.json()["policy_reason"] == "decision_unavailable"
        assert response.json()["decision"] is None


@pytest.mark.asyncio
async def test_local_generation_failure_sanitized():
    def handler(request):
        return httpx.Response(401, text="secret provider response")

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = create_app(Settings(), DemoDecider(), LocalGenerator(Settings(), upstream))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post("/api/chat", json={"question": "Explain Linux"})
        assert response.status_code == 503 and "secret provider" not in response.text
    await upstream.aclose()


class Slow(DemoDecider):
    def __init__(self):
        self.cancelled = False

    async def decide(self, *args):
        try:
            await asyncio.sleep(10)
        finally:
            self.cancelled = True


@pytest.mark.asyncio
async def test_deadline_cancels_work_and_releases_capacity():
    slow = Slow()
    app = create_app(Settings(request_timeout=0.01, decision_timeout=0.005), slow, DemoGenerator())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        for _ in range(5):
            assert (
                await client.post("/api/chat", json={"question": "Explain Linux"})
            ).status_code == 504
        assert slow.cancelled


@pytest.mark.asyncio
async def test_the_limits_come_from_the_settings():
    app = create_app(Settings(requests_per_minute=2), DemoDecider(), DemoGenerator())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        codes = [
            (await client.post("/api/chat", json={"question": "hello"})).status_code
            for _ in range(3)
        ]
    assert codes == [200, 200, 429]


@pytest.mark.asyncio
async def test_inflight_limit():
    class Blocked(DemoDecider):
        async def decide(self, *args):
            await event.wait()
            return decision()

    event = asyncio.Event()
    app = create_app(Settings(), Blocked(), DemoGenerator())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        jobs = [
            asyncio.create_task(client.post("/api/chat", json={"question": "Explain Linux"}))
            for _ in range(4)
        ]
        await asyncio.sleep(0.05)
        assert (
            await client.post("/api/chat", json={"question": "Explain Linux"})
        ).status_code == 429
        event.set()
        assert all(r.status_code == 200 for r in await asyncio.gather(*jobs))


@pytest.mark.asyncio
async def test_a_caller_without_the_key_learns_nothing_about_the_request_format():
    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    app = create_app(settings, DemoDecider(), DemoGenerator())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post("/api/chat", json={"question": "", "unknown": 1})
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid router API key"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream", "/v1/chat/completions"])
async def test_a_body_that_is_not_utf_8_is_a_body_that_is_not_json(path):
    """FastAPI answers one with a 400 of its own, which a caller without the key got too, and
    which was in no metric."""
    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    app = create_app(settings, DemoDecider(), DemoGenerator())
    headers, body = {"Content-Type": "application/json"}, '{"question": "café"}'.encode("latin-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        assert (await client.post(path, content=body, headers=headers)).status_code == 401
        headers["Authorization"] = "Bearer " + "r" * 24
        refused = await client.post(path, content=body, headers=headers)
        broken = await client.post(path, content=b"{", headers=headers)
        metrics = (await client.get("/metrics")).text
    assert refused.status_code == broken.status_code
    assert "JSON" in refused.text and "JSON" in broken.text
    assert 'router_rejected_total{reason="auth"} 1.0' in metrics
    assert 'router_rejected_total{reason="invalid"} 2.0' in metrics


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream", "/v1/chat/completions"])
async def test_a_caller_without_the_key_gets_401_for_a_body_that_is_not_json_too(path):
    """FastAPI reads the body as JSON before it asks for the key, so this caller was told where
    its JSON broke, and counted as an invalid request instead of a refused key."""
    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    app = create_app(settings, DemoDecider(), DemoGenerator())
    body = {"content": b'{"question": ', "headers": {"Content-Type": "application/json"}}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(path, **body)
        assert response.status_code == 401 and "JSON" not in response.text
        assert response.headers["www-authenticate"] == "Bearer"
        body["headers"]["Authorization"] = "Bearer " + "r" * 24
        assert (await client.post(path, **body)).status_code in (400, 422)
        metrics = (await client.get("/metrics")).text
    assert 'router_rejected_total{reason="auth"} 1.0' in metrics
    assert 'router_rejected_total{reason="invalid"} 1.0' in metrics


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "header, status",
    [
        ("Bearer " + "r" * 24, 200),
        ("bearer " + "r" * 24, 200),
        ("BEARER " + "r" * 24, 200),
        ("r" * 24, 401),
        ("Basic " + "r" * 24, 401),
        ("Bearer " + "r" * 23, 401),
        ("Bearer  " + "r" * 24, 401),
        ("Bearer", 401),
    ],
)
async def test_the_key_is_a_bearer_token_whatever_the_scheme_case(header, status):
    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    app = create_app(settings, DemoDecider(), DemoGenerator())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/chat", json={"question": "Explain Linux"}, headers={"Authorization": header}
        )
        assert response.status_code == status


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/chat", "/v1/chat/completions"])
async def test_a_refused_key_names_the_scheme_the_router_wants(path):
    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    app = create_app(settings, DemoDecider(), DemoGenerator())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(path, json={}, headers={"Authorization": "Bearer wrong"})
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
