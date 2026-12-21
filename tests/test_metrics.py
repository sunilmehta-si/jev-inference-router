"""What the metrics can tell apart."""

import re

from jev_router.config import Settings
from jev_router.metrics import Metrics


def test_a_slow_answer_has_a_bucket_of_its_own_up_to_the_request_timeout():
    """At 10 s, Prometheus's default top bucket, a 12 s answer and a 44 s one were the same."""
    metrics = Metrics()
    metrics.latency.observe(12)
    metrics.latency.observe(44)
    text = metrics.render().decode()
    for name in ("request", "first_text", "decision"):
        bounds = re.findall(rf'router_{name}_seconds_bucket{{le="([0-9.]+)"}}', text)
        assert max(map(float, bounds)) >= Settings().request_timeout, name
    count = r'router_request_seconds_bucket{{le="{}"}} (\d+)'
    assert re.search(count.format("15.0"), text)[1] == "1"
    assert re.search(count.format("45.0"), text)[1] == "2"
