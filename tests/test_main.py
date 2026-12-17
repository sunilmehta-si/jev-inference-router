import json
import os
import signal
import socket
import subprocess
import sys
import time

import httpx


def run(*args, **env):
    """The command as a user runs it. What a test sets wins over a .env file in the checkout."""
    keep = {k: os.environ[k] for k in ("PATH", "PYTHONPATH") if k in os.environ}
    return subprocess.run(
        [sys.executable, "-m", "jev_router", *args],
        env=keep | env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_check_says_whether_the_configuration_is_valid():
    good = run("check", ROUTER_MODE="demo")
    assert (good.returncode, good.stdout) == (0, "Configuration is valid, demo mode\n")


def test_a_bad_configuration_is_one_line_and_not_a_traceback():
    bad = run(ROUTER_MODE="live", ROUTER_MAX_ACTIVE="many")
    assert bad.returncode == 1 and "Traceback" not in bad.stderr
    assert bad.stderr.count("\n") == 1
    assert "ROUTER_MAX_ACTIVE must be a whole number" in bad.stderr


def test_an_unknown_command_shows_the_usage():
    assert run("chekc").returncode == 2


def test_a_stop_signal_lets_the_answer_in_progress_finish():
    """A real process with a slow model, told to stop in the middle of an answer."""
    program = """
import asyncio, sys
from jev_router import __main__, app
from jev_router.generation import DemoGenerator, Generation

class Slow(DemoGenerator):
    async def stream(self, *args):
        for word in "one two three four".split():
            yield word + " "
            await asyncio.sleep(0.2)
        yield Generation("one two three four ")

build = app.create_app
__main__.create_app = lambda settings: build(settings, generator=Slow())
sys.exit(__main__.main([]))
"""
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    env = {"ROUTER_MODE": "demo", "ROUTER_API_KEY": "", "ROUTER_PORT": str(port)}
    process = subprocess.Popen([sys.executable, "-c", program], env=os.environ | env)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}") as client:
            for _ in range(100):
                try:
                    client.get("/healthz")
                    break
                except httpx.ConnectError:
                    time.sleep(0.05)
            question = {"json": {"question": "Explain Linux"}}
            with client.stream("POST", "/api/chat/stream", **question) as response:
                lines = response.iter_lines()
                next(lines)
                process.send_signal(signal.SIGTERM)
                events = [json.loads(line) for line in lines]
        assert "".join(e.get("text", "") for e in events) == "one two three four "
        assert events[-1]["type"] == "done"
        assert process.wait(5) in (0, -signal.SIGTERM)
    finally:
        process.kill()
