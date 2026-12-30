"""The router's Prometheus metrics. Every label has a short, fixed list of values."""

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

from . import __version__
from .decision import DecisionUnavailable
from .generation import GenerationUnavailable
from .inputs import fingerprint

# Prometheus's default buckets end at 10 s, and an answer may take REQUEST_TIMEOUT_SECONDS (45 by
# default): everything slower would share +Inf and no quantile above 10 s could be told apart.
SECONDS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1,
    2.5,
    5,
    7.5,
    10,
    15,
    20,
    30,
    45,
    60,
    90,
    120,
)


class Metrics:
    def __init__(self):
        self.registry = CollectorRegistry()
        build = Gauge(
            "router_build_info", "Always 1", ["version", "inputs"], registry=self.registry
        )
        build.labels(__version__, fingerprint()).set(1)
        self.requests = self.counter(
            "router_requests_total", "Completed requests", ["route", "outcome"]
        )
        self.rejected = self.counter(
            "router_rejected_total", "Requests refused before any routing", ["reason"]
        )
        for reason in ("auth", "rate", "active", "body", "invalid"):
            self.rejected.labels(reason)
        self.latency = self.histogram("router_request_seconds", "Total request latency")
        self.first_text = self.histogram(
            "router_first_text_seconds", "From the question to the first text of a streamed answer"
        )
        self.decision_latency = self.histogram("router_decision_seconds", "Decision latency")
        self.decision_failures = self.counter(
            "router_jev_failures_total",
            "Questions without a decision from Jev, asked or not",
            ["reason"],
        )
        for reason in DecisionUnavailable.REASONS:
            self.decision_failures.labels(reason)
        self.rules_agree = self.counter(
            "router_rules_agreement_total",
            "Jev's routes that the free keyword rules would also have chosen, or not",
            ["agree"],
        )
        for agree in ("yes", "no"):
            self.rules_agree.labels(agree)
        self.spent_today = Gauge(
            "router_jev_spent_today_usd",
            "Estimated cost of today's Jev calls, counted while a daily budget is set",
            registry=self.registry,
        )
        self.cache = self.counter(
            "router_decision_cache_total",
            "Questions whose decision was remembered, or not",
            ["result"],
        )
        for result in ("hit", "miss"):
            self.cache.labels(result)
        self.jev_paused = False
        Gauge(
            "router_jev_circuit_open",
            "1 while Jev is not asked because its last calls failed",
            registry=self.registry,
        ).set_function(lambda: self.jev_paused)
        self.input_tokens = self.counter(
            "router_jev_input_tokens_total", "Jev billable input tokens"
        )

        self.generation_failures = self.counter(
            "router_generation_failures_total", "Questions the local model left open", ["reason"]
        )
        for reason in GenerationUnavailable.MESSAGES:
            self.generation_failures.labels(reason)
        self.tokens = self.counter(
            "router_llm_tokens_total", "Tokens the local model reported", ["kind"]
        )
        self.truncated = self.counter(
            "router_truncated_answers_total", "Answers cut off at max_tokens"
        )

    def count_tokens(self, generation):
        self.tokens.labels("prompt").inc(generation.prompt_tokens or 0)
        self.tokens.labels("completion").inc(generation.completion_tokens or 0)
        self.truncated.inc(generation.truncated)

    def counter(self, name, text, labels=()):
        return Counter(name, text, labels, registry=self.registry)

    def histogram(self, name, text):
        return Histogram(name, text, registry=self.registry, buckets=SECONDS)

    def render(self):
        return generate_latest(self.registry)
