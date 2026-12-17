import base64
import hashlib
import re

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings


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
