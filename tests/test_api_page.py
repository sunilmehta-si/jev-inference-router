"""The curl examples in docs/api.md, sent as they are written."""

import json
import re
from pathlib import Path

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings

PAGE = (Path(__file__).resolve().parents[1] / "docs/api.md").read_text()
EXAMPLES = re.findall(r"curl (?:-N )?http://127\.0\.0\.1:8100(\S+)[\s\\]+--json '(.+?)'", PAGE)


def test_there_is_an_example_for_every_way_to_ask():
    assert {path for path, _ in EXAMPLES} == {
        "/api/chat",
        "/api/chat/stream",
        "/v1/chat/completions",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "body"), EXAMPLES)
async def test_the_example_works(path, body):
    transport = httpx.ASGITransport(create_app(Settings()))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(path, json=json.loads(body))
    assert response.status_code == 200
    if path.endswith("/stream"):
        types = [json.loads(line)["type"] for line in response.text.splitlines()]
        assert (types[0], types[-1], set(types[1:-1])) == ("decision", "done", {"text"})
