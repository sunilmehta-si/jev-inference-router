"""One question's turn: its slot, its place in the metrics and its line in the log."""

import time

from fastapi import HTTPException

from .limits import Refused


class Turn:
    def __init__(self, request, limits, metrics):
        """Takes a slot, or refuses the request with 429."""
        self.fields, self.limits, self.metrics = request.state.log, limits, metrics
        try:
            limits.enter()
        except Refused as refused:
            metrics.rejected.labels(refused.reason).inc()
            wait = {"Retry-After": str(refused.retry_after)}
            raise HTTPException(429, refused.message, headers=wait) from None
        self.started = time.perf_counter()
        self.route, self.outcome, self.ended = "clarify", None, False

    def planned(self, plan):
        self.route = plan.route
        self.fields |= plan.log_fields()

    def end(self):
        """Gives the slot back and counts the turn, once, however the request ended."""
        if self.ended:
            return
        self.ended = True
        self.limits.leave()
        outcome = self.outcome or "error"
        self.fields["outcome"] = outcome
        self.metrics.requests.labels(self.route, outcome).inc()
        self.metrics.latency.observe(time.perf_counter() - self.started)
