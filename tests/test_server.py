"""Over a real connection, where a client can hang up."""

import asyncio
import json
import socket

import httpx
import pytest
import uvicorn

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DemoDecider
from jev_router.generation import DemoGenerator


class Endless(DemoGenerator):
    async def answer(self, *args):
        await asyncio.sleep(60)

    async def stream(self, *args):
        while True:
            yield "word "
            await asyncio.sleep(0.01)


@pytest.fixture
async def server():
    app = create_app(Settings(max_active=1), DemoDecider(), Endless())
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", access_log=False))
    task = asyncio.create_task(running.serve())
    while not running.started:
        await asyncio.sleep(0.01)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
        yield client
    running.should_exit = True
    await task


async def left(client, count):
    """Waits until the server has counted this many clients that left."""
    for _ in range(200):
        text = (await client.get("/metrics")).text
        if f'outcome="client_gone",route="local_llm"}} {count}.0' in text:
            return True
        await asyncio.sleep(0.01)
    return False


@pytest.mark.asyncio
async def test_hanging_up_frees_the_only_slot_streamed_or_not(server):
    question = {"json": {"question": "Explain Linux"}}
    async with server.stream("POST", "/api/chat/stream", **question) as response:
        # Held by a name: an iterator that is dropped here closes the connection at once.
        lines = response.aiter_lines()
        while json.loads(await anext(lines))["type"] != "text":
            pass
        assert (await server.post("/api/chat", **question)).status_code == 429
    assert await left(server, 1)
    with pytest.raises(httpx.ReadTimeout):
        await server.post("/api/chat", **question, timeout=0.2)
    assert await left(server, 2)
    async with server.stream("POST", "/api/chat/stream", **question) as response:
        assert response.status_code == 200
