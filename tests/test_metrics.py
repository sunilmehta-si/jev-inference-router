"""What the metrics can tell apart."""

import re

import pytest
from test_pipeline import Decider

from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable
from jev_router.generation import DemoGenerator
from jev_router.guards import guarded
from jev_router.metrics import Metrics
from jev_router.pipeline import Pipeline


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


@pytest.mark.asyncio
async def test_the_jev_failures_are_questions_and_not_calls():
    """The metric's own help said "Jev calls", but a question that the open circuit refuses is in
    it, and no call was made for that one."""
    settings, metrics = Settings(breaker_failures=1), Metrics()
    jev = Decider(DecisionUnavailable("timeout"))
    router = Pipeline(settings, guarded(jev, metrics, settings), DemoGenerator(), metrics)
    for topic in ("Linux", "Windows", "macOS"):
        await router.plan(f"Explain {topic}")
    text = metrics.render().decode()
    assert 'router_jev_failures_total{reason="timeout"} 1.0' in text
    assert 'router_jev_failures_total{reason="circuit_open"} 2.0' in text
    assert jev.calls == 1
    help_text = re.search(r"^# HELP router_jev_failures_total (.*)$", text, re.M)[1]
    assert help_text == "Questions without a decision from Jev, asked or not"
