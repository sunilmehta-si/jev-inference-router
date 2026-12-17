"""What stands between a question and a paid Jev call. Each guard is a decider around another."""

import time

from .decision import DecisionUnavailable


class Guard:
    def __init__(self, inner, metrics):
        self.inner, self.metrics = inner, metrics

    async def close(self):
        await self.inner.close()


class Breaker(Guard):
    """After `failures` failed calls in a row, asks Jev nothing for `seconds`, then lets one
    question through to see whether it is back. An outage then costs a caller no waiting."""

    # A refused question or an unusable answer says nothing about the next question.
    OUTAGES = {"auth", "rate_limited", "timeout", "unreachable", "upstream_error"}

    def __init__(self, inner, metrics, failures=5, seconds=30.0, clock=time.monotonic):
        super().__init__(inner, metrics)
        self.failures, self.seconds, self.clock = failures, seconds, clock
        self.failed, self.closed_again_at, self.probing = 0, 0.0, False

    @property
    def open(self):
        return self.failed >= self.failures

    async def decide(self, question, documents, reverse=False):
        probe = self.open
        if probe:
            if self.probing or self.clock() < self.closed_again_at:
                raise DecisionUnavailable("circuit_open")
            self.probing = True
        try:
            decision = await self.inner.decide(question, documents, reverse)
        except DecisionUnavailable as failure:
            if failure.reason in self.OUTAGES:
                self.failed += 1
                self.closed_again_at = self.clock() + self.seconds
            else:
                self.failed = 0
            raise
        else:
            self.failed = 0
            return decision
        finally:
            # A call that started before the circuit opened may end now; the test goes on.
            if probe:
                self.probing = False
            self.metrics.circuit_open.set(self.open)
