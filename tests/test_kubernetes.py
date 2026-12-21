"""e2e/kind.sh runs the manifest. Here: that its numbers agree with the router's own."""

import re
from pathlib import Path

import pytest

from jev_router import __version__
from jev_router.config import VARIABLES, ConfigError, Settings

MANIFEST = (Path(__file__).resolve().parents[1] / "deploy/kubernetes/router.yaml").read_text()


def number(name):
    return int(re.search(rf"{name}: (\d+)", MANIFEST)[1])


def test_the_pod_is_given_the_time_its_longest_answer_takes():
    drain = int(re.search(r"sleep: {seconds: (\d+)}", MANIFEST)[1])
    assert number("terminationGracePeriodSeconds") >= drain + Settings().request_timeout


def test_one_replica_on_the_default_port_with_settings_that_exist():
    assert number("replicas") == 1 and number("containerPort") == Settings().port
    named = set(re.findall(r"\b((?:ROUTER|LLM|TYPESAFE)_[A-Z_]+)[:=]", MANIFEST))
    assert len(named) >= 5 and named <= set(VARIABLES.values())


def test_the_keys_come_from_a_secret_and_never_from_the_manifest():
    assert "secretRef" in MANIFEST
    for key in ("TYPESAFE_API_KEY", "ROUTER_API_KEY", "LLM_API_KEY"):
        assert not re.search(rf"^\s*{key}:", MANIFEST, re.M)


def test_the_manifest_runs_this_version():
    assert re.findall(r"image: (\S+)", MANIFEST) == [
        f"ghcr.io/sunilmehta-si/jev-inference-router:{__version__}"
    ]


def test_no_service_in_the_namespace_can_set_the_routers_variables(monkeypatch):
    """A Service named router gives every pod ROUTER_PORT=tcp://IP:PORT, which is no port."""
    monkeypatch.setattr("jev_router.config.load_dotenv", lambda: None)
    monkeypatch.setenv("ROUTER_PORT", "tcp://10.96.0.5:80")
    with pytest.raises(ConfigError, match="ROUTER_PORT"):
        Settings.from_env()
    assert re.search(r"^      enableServiceLinks: false$", MANIFEST, re.M)
