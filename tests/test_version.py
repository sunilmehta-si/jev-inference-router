"""One version: the package's. The changelog, the package metadata and the API follow it."""

import re
import tomllib
from pathlib import Path

from jev_router import __version__
from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.inputs import fingerprint
from jev_router.metrics import Metrics

ROOT = Path(__file__).resolve().parents[1]


def test_the_api_and_the_package_take_the_version_from_one_place():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert "version" in project["project"]["dynamic"]
    assert project["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "jev_router.__version__"}
    assert create_app(Settings()).version == __version__


def test_the_changelog_has_the_version():
    released = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", (ROOT / "CHANGELOG.md").read_text(), re.M)
    assert released[0] == __version__


def test_the_metrics_say_which_version_runs_and_what_it_sends_to_jev():
    exposed = Metrics().render().decode()
    labels = f'inputs="{fingerprint()}",version="{__version__}"'
    assert f"router_build_info{{{labels}}} 1.0" in exposed
