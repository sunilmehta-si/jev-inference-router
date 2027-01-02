"""What stands between a question and a paid Jev call. Each guard is a decider around another."""

import asyncio
import hashlib
import time
from collections import OrderedDict
from datetime import UTC, datetime

from .decision import DecisionUnavailable
from .pricing import cost_usd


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
            # Here, and not where the caller gets it: a call whose caller left is billed as well.
            self.metrics.input_tokens.inc(decision.input_tokens or 0)
            return decision
        finally:
            # A call that started before the circuit opened may end now; the test goes on.
            if probe:
                self.probing = False
            self.metrics.jev_paused = self.open


class Cache(Guard):
    """Remembers the decision for a question, so asking it again costs nothing.

    Only a hash of the question is kept, so the process still holds no questions. The documents
    need no key of their own: they ship with the application and follow from the question.

    A question asked again while Jev is still deciding it waits for that one call instead of
    paying for a second. The call goes on if its callers leave, since it may be billed anyway,
    and what it decides is remembered."""

    def __init__(self, inner, metrics, entries=500, seconds=600.0, clock=time.monotonic):
        super().__init__(inner, metrics)
        self.entries, self.seconds, self.clock = entries, seconds, clock
        self.kept = OrderedDict()
        self.deciding = {}

    async def decide(self, question, documents, reverse=False):
        key = hashlib.sha256(f"{reverse}:{question}".encode()).digest()
        decision, expires = self.kept.get(key, (None, 0))
        if self.clock() < expires:
            self.kept.move_to_end(key)
            self.metrics.cache.labels("hit").inc()
            return decision.model_copy(update={"cached": True, "input_tokens": 0, "duration_ms": 0})
        call = self.deciding.get(key)
        if call is None:
            self.metrics.cache.labels("miss").inc()
            call = asyncio.ensure_future(self.inner.decide(question, documents, reverse))
            self.deciding[key] = call
            call.add_done_callback(lambda done: self.decided(key, done))
            return await self.result(call)
        self.metrics.cache.labels("hit").inc()
        joined = time.perf_counter()
        decision = await self.result(call)
        waited = (time.perf_counter() - joined) * 1000
        return decision.model_copy(
            update={"cached": True, "input_tokens": 0, "duration_ms": waited}
        )

    async def result(self, call):
        """The call's decision; a caller that leaves does not cancel it. Not asyncio.shield, which
        has the loop log the traceback of a call that fails later, with what Jev answered in it."""
        await asyncio.wait({call})
        return call.result()

    def decided(self, key, call):
        del self.deciding[key]
        # Reading the exception also marks it as seen when no caller is left to raise it to.
        if call.cancelled() or call.exception():
            return
        self.kept[key] = call.result(), self.clock() + self.seconds
        self.kept.move_to_end(key)
        while len(self.kept) > self.entries:
            self.kept.popitem(last=False)


class Budget(Guard):
    """Stops asking Jev once the day's calls (UTC) have cost `usd`, until the next day.

    The cost is the one Jev reports, at the public price, counted by this process since it
    started. A call whose cost is not known counts as much as the dearest one so far: one that
    reported no tokens, timed out, or was dropped when its caller left may be billed all the same.
    """

    def __init__(self, inner, metrics, usd, today=lambda: datetime.now(UTC).date()):
        super().__init__(inner, metrics)
        self.usd, self.today = usd, today
        self.day, self.spent, self.dearest = today(), 0.0, 0.0
        # Read at each scrape, so the gauge is 0 from midnight on, not from the first call after.
        metrics.spent_today.set_function(self.spent_today)

    def spent_today(self):
        return self.spent if self.today() == self.day else 0.0

    async def decide(self, question, documents, reverse=False):
        if self.today() != self.day:
            self.day, self.spent = self.today(), 0.0
        if self.spent >= self.usd:
            raise DecisionUnavailable("budget")
        cost = None
        try:
            decision = await self.inner.decide(question, documents, reverse)
            cost = cost_usd(decision.input_tokens)
            return decision
        except DecisionUnavailable as failure:
            cost = 0.0 if failure.reason in failure.UNBILLED else None
            raise
        finally:
            self.dearest = max(self.dearest, cost or 0.0)
            self.spent += self.dearest if cost is None else cost


def guarded(decider, metrics, settings):
    """`decider` behind the guards the settings ask for. A remembered decision passes none."""
    decider = Breaker(decider, metrics, settings.breaker_failures, settings.breaker_seconds)
    if settings.daily_budget_usd:
        decider = Budget(decider, metrics, settings.daily_budget_usd)
    if settings.cache_entries:
        decider = Cache(decider, metrics, settings.cache_entries, settings.cache_seconds)
    return decider
