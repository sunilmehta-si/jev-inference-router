import json
import logging

import httpx
import pytest

from jev_router import accesslog
from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable, DemoDecider
from jev_router.generation import DemoGenerator


@pytest.fixture
def lines():
    """The log lines of this test, parsed."""
    caught = []

    class Catch(logging.Handler):
        def emit(self, record):
            caught.append(json.loads(record.getMessage()))

    handler = Catch()
    accesslog.log.addHandler(handler)
    yield caught
    accesslog.log.removeHandler(handler)


def client(decider=None):
    app = create_app(Settings(), decider or DemoDecider(), DemoGenerator())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


@pytest.mark.asyncio
async def test_a_request_logs_its_route_and_outcome_but_not_the_question_or_the_key(lines):
    async with client() as c:
        answer = await c.post(
            "/api/chat",
            json={"question": "Explain zebras"},
            headers={"X-Request-ID": "trace-42", "Authorization": "Bearer private"},
        )
    assert answer.headers["X-Request-ID"] == "trace-42"
    (line,) = lines
    expected = {"request_id": "trace-42", "path": "/api/chat", "status": 200, "outcome": "ok"}
    assert line | expected | {"route": "local_llm", "reason": "accepted"} == line
    assert "zebras" not in json.dumps(line) and "private" not in json.dumps(line)


@pytest.mark.asyncio
async def test_a_failed_decision_logs_why(lines):
    class Down(DemoDecider):
        async def decide(self, *args):
            raise DecisionUnavailable("rate_limited")

    async with client(Down()) as c:
        await c.post("/api/chat", json={"question": "Explain Linux"})
    assert (lines[0]["outcome"], lines[0]["jev_failure"]) == (
        "decision_unavailable",
        "rate_limited",
    )


@pytest.mark.asyncio
async def test_a_request_id_that_could_forge_a_log_line_is_replaced(lines):
    async with client() as c:
        answer = await c.get("/api/config", headers={"X-Request-ID": 'x" , "status": 200'})
    assert len(answer.headers["X-Request-ID"]) == 16
    assert lines[0]["request_id"] == answer.headers["X-Request-ID"]


@pytest.mark.asyncio
async def test_successful_probes_are_not_logged(lines):
    async with client() as c:
        for path in ("/healthz", "/readyz", "/metrics", "/missing"):
            await c.get(path)
    assert [line["path"] for line in lines] == ["/missing"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/chat", "/v1/chat/completions"])
async def test_a_mistake_of_the_router_itself_is_a_500_like_any_other_answer(lines, path):
    """The 500 was written outside the router's own middleware: the log line had no status, and
    the answer no ID to find that line by, no security headers, and no JSON."""

    class Broken(DemoGenerator):
        async def answer(self, *args):
            raise RuntimeError("private detail")

    app = create_app(Settings(), DemoDecider(), Broken())
    transport = httpx.ASGITransport(app, raise_app_exceptions=False)
    question = {
        "/api/chat": {"question": "Explain zebras"},
        "/v1/chat/completions": {
            "model": "jev-router",
            "messages": [{"role": "user", "content": "Explain zebras"}],
        },
    }[path]
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        answer = await c.post(path, json=question, headers={"X-Request-ID": "trace-42"})
    says = "The router failed to answer"
    openai = {"message": says, "type": "router_error", "param": None, "code": None}
    assert answer.status_code == 500
    assert answer.json() == ({"error": openai} if path.startswith("/v1/") else {"detail": says})
    assert answer.headers["X-Request-ID"] == "trace-42"
    assert answer.headers["X-Content-Type-Options"] == "nosniff"
    assert (lines[0]["status"], lines[0]["outcome"]) == (500, "error")
    with pytest.raises(RuntimeError):  # The server still gets it, and logs the traceback.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as c:
            await c.post(path, json=question)
