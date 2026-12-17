"""promtool tests what the alerts do (make alerts-check). Here: that their metrics exist."""

import re
from pathlib import Path

from jev_router.metrics import Metrics

ALERTS = Path(__file__).resolve().parents[1] / "deploy/prometheus/alerts.yaml"


def test_every_metric_and_label_value_in_the_alerts_is_one_the_router_has():
    text, exposed = ALERTS.read_text(), Metrics().render().decode()
    names = set(re.findall(r"\brouter_[a-z_]+", text))
    assert len(names) >= 4
    for name in names:
        assert f"# TYPE {name} " in exposed, name
    for name, reason in re.findall(r'(router_[a-z_]+){reason="(\w+)"}', text):
        assert f'{name}{{reason="{reason}"}} 0.0' in exposed
