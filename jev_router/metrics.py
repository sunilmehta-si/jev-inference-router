"""The router's Prometheus metrics. Every label has a short, fixed list of values."""

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest

from .decision import DecisionUnavailable


class Metrics:
    def __init__(self):
        self.registry = CollectorRegistry()
        self.requests = self.counter(
            "router_requests_total", "Completed requests", ["route", "outcome"]
        )
        self.rejected = self.counter(
            "router_rejected_total", "Requests refused before any routing", ["reason"]
        )
        for reason in ("auth", "rate", "active", "body", "invalid"):
            self.rejected.labels(reason)
        self.latency = self.histogram("router_request_seconds", "Total request latency")
        self.decision_latency = self.histogram("router_decision_seconds", "Decision latency")
        self.decision_failures = self.counter(
            "router_jev_failures_total", "Jev calls without a usable decision", ["reason"]
        )
        for reason in DecisionUnavailable.REASONS:
            self.decision_failures.labels(reason)
        self.input_tokens = self.counter(
            "router_jev_input_tokens_total", "Jev billable input tokens"
        )

    def counter(self, name, text, labels=()):
        return Counter(name, text, labels, registry=self.registry)

    def histogram(self, name, text, **options):
        return Histogram(name, text, registry=self.registry, **options)

    def render(self):
        return generate_latest(self.registry)
