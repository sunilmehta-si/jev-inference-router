"""docs/operations.md lists every metric and every reason there is, and no other."""

import re
from pathlib import Path

from jev_router.decision import DecisionUnavailable
from jev_router.metrics import Metrics

PAGE = (Path(__file__).resolve().parents[1] / "docs/operations.md").read_text()


def rows(heading):
    section = PAGE.split(f"\n## {heading}\n")[1].split("\n## ")[0]
    return set(re.findall(r"^\| `(\w+)` \|", section, re.M))


def test_every_metric_is_listed():
    exposed = set(re.findall(r"^# TYPE (router_\w+) ", Metrics().render().decode(), re.M))
    created = {name for name in exposed if name.endswith("_created")}
    assert rows("Metrics") == exposed - created


def test_every_failure_of_jev_is_listed():
    assert rows("When Jev fails") == set(DecisionUnavailable.REASONS)
