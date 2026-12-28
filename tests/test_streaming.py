import asyncio
import json

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DemoDecider
from jev_router.generation import DemoGenerator, Generation, GenerationUnavailable


class Script(DemoGenerator):
    """Streams the given pieces; an exception is raised, a number is a wait in seconds."""

    def __init__(self, *items):
        self.items, self.closed = items, False

    async def stream(self, *args):
        try:
            for item in self.items:
                if isinstance(item, Exception):
                    raise item
                if isinstance(item, float):
                    await asyncio.sleep(item)
                else:
                    yield item
        finally:
            self.closed = True


def app_with(*items, **settings):
    script = Script(*items)
    return create_app(Settings(**settings), DemoDecider(), script), script


async def ask(app, question="Explain Linux", path="/api/chat/stream"):
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(path, json={"question": question})
        return response, [json.loads(line) for line in response.text.splitlines()]


async def outcomes(app):
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        text = (await client.get("/metrics")).text
    return [line for line in text.splitlines() if line.startswith("router_requests_total{")]


@pytest.mark.asyncio
async def test_the_decision_comes_first_then_the_text_then_the_totals():
    app, _ = app_with("Linux ", "is.", Generation("Linux is.", 40, 3))
    response, events = await ask(app)
    assert response.headers["content-type"] == "application/x-ndjson"
    assert [e["type"] for e in events] == ["decision", "text", "text", "done"]
    assert events[0]["route"] == "local_llm" and "answer" not in events[0]
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Linux is."
    assert events[-1]["usage"] == {"prompt_tokens": 40, "completion_tokens": 3}
    assert 0 <= events[-1]["timing"]["first_text_ms"] <= events[-1]["timing"]["total_ms"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "question",
    ["Explain Linux", "How do I set up this router?", "Fix it", "What is the router mode?"],
)
async def test_both_routes_give_the_same_answer_and_the_same_decision(question):
    app = create_app(Settings())
    whole = (await ask(app, question, "/api/chat"))[1][0]
    _, events = await ask(app, question)
    assert "".join(e["text"] for e in events if e["type"] == "text") == whole["answer"]
    streamed = {k: v for e in (events[0], events[-1]) for k, v in e.items()}
    for key in ("route", "policy_reason", "decision", "sources", "truncated", "usage"):
        assert streamed[key] == whole[key], key


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("items", "settings", "status", "outcome"),
    [
        (("Half", GenerationUnavailable("upstream_error")), {}, 503, "generation_unavailable"),
        (("Half", 5.0), {"request_timeout": 0.1, "decision_timeout": 0.05}, 504, "timeout"),
    ],
)
async def test_a_failure_after_the_first_text_is_the_last_event(items, settings, status, outcome):
    app, script = app_with(*items, max_active=1, **settings)
    for _ in range(2):  # The second question needs the slot of the first.
        response, events = await ask(app)
        assert [e["type"] for e in events] == ["decision", "text", "error"]
        assert events[-1]["status"] == status and events[-1]["detail"]
    assert script.closed
    assert await outcomes(app) == [
        f'router_requests_total{{outcome="{outcome}",route="local_llm"}} 2.0'
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("leaves_after", ["nothing", "the first text"])
async def test_a_reader_that_leaves_stops_the_generation_and_frees_the_slot(leaves_after):
    app, script = app_with("Linux ", 10.0, "is.", max_active=1)
    gone = asyncio.Event()
    body = [{"type": "http.request", "body": b'{"question": "Explain Linux"}'}]

    async def receive():
        if body:
            return body.pop()
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if leaves_after == "nothing" or b'"text"' in message.get("body", b""):
            gone.set()
            await asyncio.sleep(0)

    scope = {
        "type": "http",
        "asgi": {"spec_version": "2.3"},
        "method": "POST",
        "path": "/api/chat/stream",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    await asyncio.wait_for(app(scope, receive, send), 3)
    (line,) = await outcomes(app)
    assert 'outcome="client_gone"' in line
    script.items = ("Linux.", Generation("Linux."))
    assert (await ask(app))[0].status_code == 200, "the one slot is free again"


@pytest.mark.asyncio
async def test_a_refusal_is_a_status_and_not_an_event():
    app, _ = app_with(Generation("x"), requests_per_minute=1)
    await ask(app)
    response, body = await ask(app)
    assert response.status_code == 429 and int(response.headers["retry-after"]) > 50


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream"])
async def test_a_model_that_hangs_counts_as_a_failure_of_the_model(path):
    """The request's deadline ends such an answer before the model's own timeout can, so
    router_generation_failures_total stayed at 0 and LocalModelFailing never fired."""

    class Hanging(DemoGenerator):
        async def answer(self, *args):
            await asyncio.sleep(10)

        async def stream(self, *args):
            await asyncio.sleep(10)
            yield "never"

    class HangingJev(DemoDecider):
        async def decide(self, *args):
            await asyncio.sleep(10)

    async def failures(decider, generator):
        settings = Settings(request_timeout=0.05, decision_timeout=0.04)
        app = create_app(settings, decider, generator)
        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            asked = await client.post(path, json={"question": "Explain Linux"})
            assert "time budget" in asked.text
            metrics = (await client.get("/metrics")).text
        return 'router_generation_failures_total{reason="timeout"} 1.0' in metrics

    assert await failures(DemoDecider(), Hanging())
    assert not await failures(HangingJev(), DemoGenerator()), "the model was not asked"


@pytest.mark.asyncio
async def test_a_reader_too_slow_for_the_deadline_is_no_failure_of_the_model():
    """The time can also run out while a piece is out with the reader. The model was quick."""
    times = {"request_timeout": 0.1, "decision_timeout": 0.05}
    app, _ = app_with("one ", 0.01, "two ", Generation("one two ", 1, 2), **times)
    body = json.dumps({"question": "Explain Linux"}).encode()
    scope = {"type": "http", "method": "POST", "path": "/api/chat/stream", "query_string": b""}
    scope |= {"headers": [(b"content-type", b"application/json")], "asgi": {"version": "3.0"}}
    asked, sent = iter([{"type": "http.request", "body": body}]), []

    async def receive():
        return next(asked, None) or await asyncio.sleep(10)

    async def send(message):
        sent.append(message.get("body", b""))
        if b"one " in sent[-1]:
            await asyncio.sleep(0.2)

    await app(scope, receive, send)
    assert b"time budget" in b"".join(sent)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t") as client:
        metrics = (await client.get("/metrics")).text
    assert 'router_requests_total{outcome="timeout",route="local_llm"} 1.0' in metrics
    assert 'router_generation_failures_total{reason="timeout"} 0.0' in metrics
