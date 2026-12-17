import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DemoDecider
from jev_router.generation import GenerationUnavailable, LocalGenerator


def generator(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LocalGenerator(Settings(llm_key="llm-key"), client)


def completion(text="An answer.", finish="stop", **body):
    choice = {"message": {"role": "assistant", "content": text}, "finish_reason": finish}
    return httpx.Response(200, json={"choices": [choice]} | body)


def refused(request):
    raise httpx.ConnectError("secret-host")


def stalled(request):
    raise httpx.ReadTimeout("slow")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (lambda r: httpx.Response(401, text="secret"), "auth"),
        (lambda r: httpx.Response(429, headers={"Retry-After": "7"}), "overloaded"),
        (lambda r: httpx.Response(503), "overloaded"),
        (lambda r: httpx.Response(404, text="secret model path"), "rejected"),
        (lambda r: httpx.Response(500), "upstream_error"),
        (lambda r: httpx.Response(200, text="<html>secret</html>"), "invalid_response"),
        (lambda r: httpx.Response(200, json={"choices": []}), "invalid_response"),
        (lambda r: completion(text="  "), "invalid_response"),
        (refused, "unreachable"),
        (stalled, "timeout"),
    ],
)
async def test_every_failure_has_a_reason_and_a_message_without_details(handler, reason):
    app = create_app(Settings(), DemoDecider(), generator(handler))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post("/api/chat", json={"question": "Explain Linux"})
        metrics = (await client.get("/metrics")).text
    assert response.status_code == 503
    assert response.json() == {"detail": GenerationUnavailable.MESSAGES[reason]}
    assert "secret" not in response.text
    assert f'router_generation_failures_total{{reason="{reason}"}} 1.0' in metrics


@pytest.mark.asyncio
async def test_a_busy_gateway_passes_its_retry_after_on():
    busy = generator(lambda r: httpx.Response(429, headers={"Retry-After": "7"}))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(create_app(Settings(), DemoDecider(), busy)),
        base_url="http://test",
    ) as client:
        response = await client.post("/api/chat", json={"question": "Explain Linux"})
    assert response.headers["Retry-After"] == "7"


@pytest.mark.asyncio
async def test_an_answer_cut_off_at_the_limit_says_so_and_its_tokens_are_counted():
    usage = {"prompt_tokens": 40, "completion_tokens": 16}
    cut = generator(lambda r: completion("Readiness probes are", "length", usage=usage))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(create_app(Settings(), DemoDecider(), cut)),
        base_url="http://test",
    ) as client:
        answer = {"question": "Explain Linux", "max_tokens": 16}
        body = (await client.post("/api/chat", json=answer)).json()
        metrics = (await client.get("/metrics")).text
    assert body["truncated"] is True and body["usage"] == usage
    assert 'router_llm_tokens_total{kind="completion"} 16.0' in metrics
    assert "router_truncated_answers_total 1.0" in metrics
