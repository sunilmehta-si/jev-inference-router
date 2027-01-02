import asyncio
from datetime import date

import pytest
from test_pipeline import Decider, decision

from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable
from jev_router.generation import DemoGenerator
from jev_router.guards import Breaker, Budget, Cache, guarded
from jev_router.metrics import Metrics
from jev_router.pipeline import Pipeline
from jev_router.pricing import cost_usd


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


async def ask(guard, times=1):
    """The reason of each failure, or "ok"."""
    reasons = []
    for _ in range(times):
        try:
            await guard.decide("Explain Linux", [])
            reasons.append("ok")
        except DecisionUnavailable as failure:
            reasons.append(failure.reason)
    return reasons


@pytest.mark.asyncio
async def test_after_failures_in_a_row_jev_is_left_alone_then_tried_once():
    jev, clock = Decider(DecisionUnavailable("timeout")), Clock()
    breaker = Breaker(jev, Metrics(), failures=3, seconds=30, clock=clock)
    assert await ask(breaker, 5) == ["timeout"] * 3 + ["circuit_open"] * 2
    assert jev.calls == 3
    clock.now += 30
    assert await ask(breaker, 3) == ["timeout", "circuit_open", "circuit_open"]
    clock.now += 30
    jev.result = decision()
    assert await ask(breaker, 3) == ["ok"] * 3


@pytest.mark.asyncio
async def test_a_failure_about_one_question_does_not_count_as_an_outage():
    jev = Decider(DecisionUnavailable("rejected"))
    assert await ask(Breaker(jev, Metrics(), failures=2), 4) == ["rejected"] * 4


@pytest.mark.asyncio
async def test_only_one_question_at_a_time_tests_whether_jev_is_back():
    release = asyncio.Event()

    class Waiting(Decider):
        async def decide(self, *args):
            self.calls += 1
            if self.calls > 1:
                await release.wait()
                return decision()
            raise DecisionUnavailable("unreachable")

    jev, clock = Waiting(None), Clock()
    breaker = Breaker(jev, Metrics(), failures=1, seconds=30, clock=clock)
    await ask(breaker)
    clock.now += 30
    first = asyncio.create_task(ask(breaker))
    await asyncio.sleep(0)
    assert await ask(breaker) == ["circuit_open"]
    # The caller of the test question leaves: the next question takes its place.
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    release.set()
    assert await ask(breaker, 2) == ["ok", "ok"]


@pytest.mark.asyncio
async def test_a_repeated_question_is_decided_once_and_costs_nothing_the_second_time():
    jev, clock = Decider(decision(input_tokens=400, duration_ms=380)), Clock()
    cache = Cache(jev, Metrics(), entries=10, seconds=600, clock=clock)
    first = await cache.decide("Explain Linux", [])
    again = await cache.decide("Explain Linux", [])
    assert (first.cached, first.input_tokens) == (False, 400)
    assert (again.cached, again.input_tokens, again.duration_ms) == (True, 0, 0)
    assert again.probabilities == first.probabilities and jev.calls == 1
    clock.now += 600
    assert (await cache.decide("Explain Linux", [])).cached is False
    assert "Explain Linux" not in repr(cache.kept)


@pytest.mark.asyncio
async def test_a_question_asked_again_while_jev_decides_it_waits_for_the_same_call():
    release = asyncio.Event()

    class Slow(Decider):
        async def decide(self, *args):
            self.calls += 1
            await release.wait()
            return decision(input_tokens=400)

    jev, metrics = Slow(None), Metrics()
    cache = Cache(jev, metrics)
    asked = [asyncio.create_task(cache.decide("Explain Linux", [])) for _ in range(3)]
    await asyncio.sleep(0)
    release.set()
    first, *others = await asyncio.gather(*asked)
    assert jev.calls == 1, "three callers, one paid call"
    assert (first.cached, first.input_tokens) == (False, 400)
    assert [(o.cached, o.input_tokens) for o in others] == [(True, 0)] * 2
    assert 'router_decision_cache_total{result="hit"} 2.0' in metrics.render().decode()


@pytest.mark.asyncio
async def test_a_question_that_joins_a_call_waited_only_since_it_was_asked():
    """It was given the duration of the whole call, so its decision_ms was above its total_ms."""

    class Slow(Decider):
        async def decide(self, *args):
            await asyncio.sleep(0.3)
            return decision(duration_ms=300)

    cache = Cache(Slow(None), Metrics())
    first = asyncio.create_task(cache.decide("Explain Linux", []))
    await asyncio.sleep(0.2)
    joined = await cache.decide("Explain Linux", [])
    assert (await first).duration_ms == 300
    assert joined.cached and 0 < joined.duration_ms < 200


@pytest.mark.asyncio
async def test_a_call_whose_caller_left_is_still_remembered():
    release = asyncio.Event()

    class Slow(Decider):
        async def decide(self, *args):
            self.calls += 1
            await release.wait()
            return decision()

    jev = Slow(None)
    cache = Cache(jev, Metrics())
    left = asyncio.create_task(cache.decide("Explain Linux", []))
    await asyncio.sleep(0)
    left.cancel()
    await asyncio.gather(left, return_exceptions=True)
    release.set()
    await asyncio.sleep(0)
    assert (await cache.decide("Explain Linux", [])).cached is True
    assert jev.calls == 1


@pytest.mark.asyncio
async def test_the_cache_forgets_the_question_not_asked_for_longest():
    jev = Decider(decision())
    cache = Cache(jev, Metrics(), entries=2)
    for question in ("a", "b", "a", "c", "a", "b"):
        await cache.decide(question, [])
    assert jev.calls == 4, "a, b and c once each, and b again after c pushed it out"


@pytest.mark.asyncio
async def test_a_failure_is_not_remembered():
    jev = Decider(DecisionUnavailable("rejected"))
    cache = Cache(jev, Metrics())
    await ask(cache)
    jev.result = decision()
    assert await ask(cache) == ["ok"]


def test_the_settings_choose_the_guards():
    jev = Decider(decision())
    assert isinstance(guarded(jev, Metrics(), Settings()), Cache)
    assert isinstance(guarded(jev, Metrics(), Settings(cache_entries=0)), Breaker)


@pytest.mark.asyncio
async def test_the_budget_stops_the_calls_until_the_next_day():
    day = [date(2026, 12, 17)]
    # One million tokens cost $0.042.
    jev, metrics = Decider(decision(input_tokens=1_000_000)), Metrics()
    budget = Budget(jev, metrics, usd=0.08, today=lambda: day[0])
    assert await ask(budget, 4) == ["ok", "ok", "budget", "budget"]
    assert jev.calls == 2
    assert "router_jev_spent_today_usd 0.084" in metrics.render().decode()
    day[0] = date(2026, 12, 18)
    assert await ask(budget) == ["ok"]


@pytest.mark.asyncio
async def test_a_call_of_unknown_cost_counts_as_the_dearest_so_far():
    jev = Decider(decision(input_tokens=1_000_000))
    budget = Budget(jev, Metrics(), usd=0.08)
    await ask(budget)
    jev.result = decision(input_tokens=None)
    assert await ask(budget, 2) == ["ok", "budget"]


def test_a_remembered_decision_does_not_touch_the_budget():
    guards = guarded(Decider(decision()), Metrics(), Settings(daily_budget_usd=1))
    assert [type(g) for g in (guards, guards.inner, guards.inner.inner)] == [Cache, Budget, Breaker]


@pytest.mark.asyncio
async def test_a_call_that_may_be_billed_counts_and_one_that_was_turned_away_does_not():
    jev = Decider(decision(input_tokens=1_000_000))
    budget = Budget(jev, Metrics(), usd=1)
    await ask(budget)
    once = budget.spent
    for reason, calls in (("auth", 1), ("unreachable", 1), ("timeout", 2), ("upstream_error", 3)):
        jev.result = DecisionUnavailable(reason)
        await ask(budget)
        assert budget.spent == pytest.approx(once * calls), reason

    class Hanging(Decider):
        async def decide(self, *args):
            await asyncio.sleep(60)

    budget.inner = Hanging(None)
    asked = asyncio.create_task(ask(budget))
    await asyncio.sleep(0)
    asked.cancel()
    await asyncio.gather(asked, return_exceptions=True)
    assert budget.spent == pytest.approx(once * 4), "its caller left, Jev may still charge"


@pytest.mark.asyncio
async def test_the_spend_shown_is_back_at_zero_at_midnight_without_a_call():
    day = [date(2026, 12, 17)]
    jev, metrics = Decider(decision(input_tokens=1_000_000)), Metrics()
    budget = Budget(jev, metrics, usd=0.08, today=lambda: day[0])
    await ask(budget)
    assert "router_jev_spent_today_usd 0.042\n" in metrics.render().decode()
    day[0] = date(2026, 12, 18)
    assert "router_jev_spent_today_usd 0.0\n" in metrics.render().decode()
    assert jev.calls == 1


@pytest.mark.asyncio
async def test_the_tokens_of_a_call_whose_caller_left_are_counted_too():
    """The call goes on and is billed. The budget counted it, router_jev_input_tokens_total did
    not, so the two disagreed about the same calls."""
    release = asyncio.Event()

    class Slow(Decider):
        async def decide(self, *args):
            await release.wait()
            return decision(input_tokens=400)

    settings, metrics = Settings(daily_budget_usd=1), Metrics()
    router = Pipeline(settings, guarded(Slow(None), metrics, settings), DemoGenerator(), metrics)
    left = asyncio.create_task(router.plan("Explain Linux"))
    await asyncio.sleep(0)
    left.cancel()
    await asyncio.gather(left, return_exceptions=True)
    release.set()
    await asyncio.sleep(0.01)
    assert "router_jev_input_tokens_total 400.0" in metrics.render().decode()
    await router.plan("Explain Linux")
    await router.plan("Explain Windows")
    text = metrics.render().decode()
    assert "router_jev_input_tokens_total 800.0" in text, "once a call, and none for a cached one"
    spent = metrics.registry.get_sample_value("router_jev_spent_today_usd")
    assert spent == pytest.approx(cost_usd(800)), "what the budget counted for the same calls"


@pytest.mark.asyncio
@pytest.mark.parametrize("joined", [False, True])
async def test_a_call_that_fails_after_its_caller_left_writes_nothing_to_the_log(joined):
    """asyncio.shield reports such a failure to the event loop, which logged its traceback with what
    Jev had answered in it."""
    release, reported = asyncio.Event(), []

    class Refusing(Decider):
        async def decide(self, *args):
            await release.wait()
            raise DecisionUnavailable("rejected") from ValueError("what Jev answered")

    asyncio.get_running_loop().set_exception_handler(lambda loop, seen: reported.append(seen))
    cache = Cache(Refusing(None), Metrics())
    callers = [asyncio.create_task(ask(cache)) for _ in range(1 + joined)]
    await asyncio.sleep(0)
    callers[-1].cancel()
    await asyncio.gather(callers[-1], return_exceptions=True)
    release.set()
    assert await asyncio.gather(*callers[:-1]) == [["rejected"]] * joined
    await asyncio.sleep(0.01)
    assert not reported and not cache.deciding
