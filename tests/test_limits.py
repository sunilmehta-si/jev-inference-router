import pytest

from jev_router.limits import Limits, Refused


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def test_retry_after_is_when_the_oldest_request_leaves_the_window():
    clock = Clock()
    limits = Limits(per_minute=2, active=10, clock=clock)
    limits.enter()
    clock.now += 45
    limits.enter()
    with pytest.raises(Refused) as refused:
        limits.enter()
    assert (refused.value.reason, refused.value.retry_after) == ("rate", 15)
    # Waiting exactly as long as it said is enough.
    clock.now += refused.value.retry_after
    limits.enter()


def test_a_refused_request_takes_neither_a_slot_nor_a_place_in_the_window():
    limits = Limits(per_minute=10, active=1, clock=Clock())
    limits.enter()
    for _ in range(20):
        with pytest.raises(Refused) as refused:
            limits.enter()
        assert refused.value.reason == "active"
    limits.leave()
    limits.enter()
    assert limits.active == 1 and len(limits.arrivals) == 2
