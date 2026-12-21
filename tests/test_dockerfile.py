"""The image builds from a base pinned by digest and runs as a non-root user."""

import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from jev_router.config import Settings

DOCKERFILE = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()


def test_every_base_image_is_pinned_by_digest():
    froms = re.findall(r"^FROM\s+(\S+)", DOCKERFILE, re.M)
    assert froms
    for image in froms:
        assert re.search(r"@sha256:[0-9a-f]{64}$", image), f"{image} is not pinned by digest"


def test_the_container_runs_as_a_non_root_user():
    users = re.findall(r"^USER\s+(\S+)", DOCKERFILE, re.M)
    assert users and users[-1] not in ("root", "0")


def test_dependencies_are_installed_from_the_tested_versions():
    assert re.search(r"pip install .*-c requirements-tested\.txt", DOCKERFILE)


def health_check():
    """The HEALTHCHECK's command, as Docker runs it: exec form, a JSON array."""
    (command,) = re.findall(r"^HEALTHCHECK .*?\bCMD (\[.*?\])$", DOCKERFILE, re.M | re.S)
    return json.loads(command)


def test_the_image_has_a_health_check_that_asks_the_port_it_exposes():
    (port,) = re.findall(r"^EXPOSE (\d+)", DOCKERFILE, re.M)
    assert int(port) == Settings().port
    assert re.search(rf"or {port}\}}/healthz", health_check()[-1])


class Healthy(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/healthz" else 404)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.mark.parametrize("variable", ["{port}", " {port} "])
def test_the_health_check_follows_router_port(variable):
    """A container started with ROUTER_PORT=9000 listens there, and is healthy there."""
    with HTTPServer(("127.0.0.1", 0), Healthy) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        env = os.environ | {"ROUTER_PORT": variable.format(port=port)}
        python, *rest = health_check()
        assert python == "python"
        checked = subprocess.run([sys.executable, *rest], env=env, capture_output=True, timeout=10)
        server.shutdown()
    assert checked.returncode == 0, checked.stderr.decode()
