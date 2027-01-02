import asyncio
import base64
import hashlib
import re

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DemoDecider
from jev_router.generation import DemoGenerator
from jev_router.metrics import Metrics
from jev_router.web import BodyLimit


def client(app=None):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app or create_app(Settings())), base_url="http://test"
    )


@pytest.mark.asyncio
async def test_every_response_has_the_security_headers_errors_included():
    async with client() as c:
        answers = [
            await c.get("/healthz"),
            await c.get("/no-such-page"),
            await c.post("/api/chat", content=b"x" * 17000),
            await c.post("/api/chat", json={"question": ""}),
        ]
    assert [a.status_code for a in answers] == [200, 404, 413, 422]
    for answer in answers:
        assert answer.headers["Cache-Control"] == "no-store"
        assert answer.headers["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in answer.headers["Content-Security-Policy"]


@pytest.mark.asyncio
async def test_the_docs_page_may_load_what_it_needs_and_nothing_else():
    async with client() as c:
        page = await c.get("/docs")
        policy = page.headers["Content-Security-Policy"]
        scripts = next(p for p in policy.split("; ") if p.startswith("script-src"))
        for url in re.findall(r'<script src="([^"]+)"', page.text):
            assert url.startswith("https://cdn.jsdelivr.net/") and "cdn.jsdelivr.net" in scripts
        (inline,) = re.findall(r"<script>(.*?)</script>", page.text, re.S)
        digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
        assert f"'sha256-{digest}'" in scripts and "unsafe-inline" not in scripts
        assert "fastapi.tiangolo.com" not in page.text
        # The chat page keeps the strict policy.
        assert "jsdelivr" not in (await c.get("/")).headers["Content-Security-Policy"]


def samples(text, name):
    """{labels: value} of one metric."""
    return {m[1]: float(m[2]) for m in re.finditer(rf"^{name}(?:{{(.*?)}})? (\S+)$", text, re.M)}


@pytest.mark.asyncio
async def test_every_refusal_is_counted_by_reason():
    settings = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)
    key = {"Authorization": "Bearer " + "r" * 24}
    async with client(create_app(settings, DemoDecider(), DemoGenerator())) as c:
        await c.post("/api/chat", json={"question": "hello"})
        await c.post("/api/chat", json={"question": ""}, headers=key)
        await c.post("/api/chat", content=b"x" * 17000, headers=key)
        for _ in range(32):
            await c.post("/api/chat", json={"question": "hello"}, headers=key)
        text = (await c.get("/metrics")).text
    assert samples(text, "router_rejected_total") == {
        'reason="auth"': 1,
        'reason="rate"': 2,
        'reason="active"': 0,
        'reason="body"': 1,
        'reason="invalid"': 1,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "field"),
    [
        # Half of a surrogate pair, which JSON can spell and UTF-8 cannot carry.
        (b'{"question": "Explain \\ud83d Linux"}', "question"),
        (b'{"question": "Explain Linux", "max_tokens": NaN}', "max_tokens"),
        (b'{"question": Infinity}', "question"),
    ],
)
async def test_a_refusal_does_not_fail_on_the_value_it_would_repeat(body, field):
    """FastAPI's 422 repeats what was sent; these cannot be sent back, and the answer was a 500
    whose traceback had the question in it."""
    async with client() as c:
        answer = await c.post(
            "/api/chat", content=body, headers={"Content-Type": "application/json"}
        )
        assert answer.status_code == 422
        (error,) = answer.json()["detail"]
        assert error["loc"] == ["body", field] and error["msg"]
        blank = (await c.post("/api/chat", json={"question": ""})).json()["detail"][0]
        assert blank["input"] == "", "a value that can be repeated still is"


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ['{"question": %s}', '{"question": "Explain Linux", "x": %s}'])
async def test_a_value_nested_too_deep_to_be_repeated_is_refused_and_not_a_500(body):
    """JSON of a few kilobytes is read at a depth at which writing it back ran out of stack."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(create_app(Settings()), raise_app_exceptions=False),
        base_url="http://test",
    ) as c:
        answer = await c.post(
            "/api/chat",
            content=body % ("[" * 2000 + "]" * 2000),
            headers={"Content-Type": "application/json"},
        )
    assert answer.status_code == 422
    (error,) = answer.json()["detail"]
    assert error["loc"][0] == "body" and error["msg"]


async def post(app, messages, headers=()):
    """Sends a POST one ASGI message at a time. Returns (status, body, messages not read)."""
    sent = []
    scope = {"type": "http", "method": "POST", "path": "/", "headers": list(headers)}

    async def receive():
        if messages:
            return messages.pop(0)
        await asyncio.Event().wait()

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    return sent[0]["status"], sent[1]["body"].decode(), len(messages)


async def unreachable(scope, receive, send):
    raise AssertionError("the application must not see a refused body")


def part(data, more=True):
    return {"type": "http.request", "body": data, "more_body": more}


@pytest.mark.asyncio
async def test_a_body_that_declares_its_size_is_refused_before_it_is_read():
    limit = BodyLimit(unreachable, Metrics().rejected, limit=1024)
    status, body, unread = await post(limit, [part(b"x" * 2000)], [(b"content-length", b"2000")])
    assert (status, unread) == (413, 1) and "1 KiB" in body


@pytest.mark.asyncio
async def test_a_chunked_body_is_refused_at_the_first_chunk_over_the_limit():
    limit = BodyLimit(unreachable, Metrics().rejected, limit=1024)
    assert (await post(limit, [part(b"x" * 600)] * 4))[::2] == (413, 2)


@pytest.mark.asyncio
async def test_a_body_that_never_finishes_is_given_up():
    metrics = Metrics()
    limit = BodyLimit(unreachable, metrics.rejected, timeout=0.05)
    status, body, _ = await post(limit, [part(b'{"question":')])
    assert status == 408 and "0.05 seconds" in body
    assert samples(metrics.render().decode(), "router_rejected_total")['reason="body"'] == 1


@pytest.mark.asyncio
async def test_a_client_that_leaves_stops_the_work_and_frees_its_slot():
    class Slow(DemoDecider):
        cancelled = False

        async def decide(self, *args):
            deciding.set()
            try:
                await asyncio.sleep(10)
            finally:
                self.cancelled = True

    deciding, slow, sent = asyncio.Event(), Slow(), []
    app = create_app(Settings(max_active=1), slow, DemoGenerator())
    messages = [part(b'{"question": "Explain Linux"}', more=False)]

    async def receive():
        if messages:
            return messages.pop(0)
        await deciding.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/api/chat", "query_string": b""}
    headers = [(b"content-type", b"application/json")]
    await asyncio.wait_for(app(scope | {"headers": headers}, receive, send), 2)
    assert slow.cancelled
    async with client(app) as c:
        text = (await c.get("/metrics")).text
        outcome = 'outcome="client_gone",route="clarify"'
        assert samples(text, "router_requests_total") == {outcome: 1}
        slow.decide = DemoDecider().decide
        answer = await c.post("/api/chat", json={"question": "Explain Linux"})
        assert answer.status_code == 200, "the one slot is free again"
