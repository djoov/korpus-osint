"""Per-provider limiter (OSINT_DESIGN.md §4): gap, cool-down, bounded waiting."""

import threading
from datetime import timedelta

import pytest

from app.discovery.contract import ProviderError
from app.discovery.limiter import ProviderLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def limiter(clock: FakeClock, gap: float = 1.0) -> ProviderLimiter:
    return ProviderLimiter("Example", gap, clock=clock, sleep=clock.sleep)


def test_first_request_does_not_wait(clock: FakeClock) -> None:
    with limiter(clock).slot(10):
        pass
    assert clock.slept == []


def test_requests_keep_the_minimum_gap(clock: FakeClock) -> None:
    lim = limiter(clock, gap=1.0)
    with lim.slot(10):
        clock.now += 0.25  # the request takes 0.25 s
    with lim.slot(10):
        pass
    assert clock.slept == [pytest.approx(1.0)]  # the gap counts from the end of the last


def test_no_wait_once_the_gap_has_passed(clock: FakeClock) -> None:
    lim = limiter(clock)
    with lim.slot(10):
        pass
    clock.now += 5
    with lim.slot(10):
        pass
    assert clock.slept == []


def test_cool_down_delays_the_next_request(clock: FakeClock) -> None:
    lim = limiter(clock)
    lim.cool_down(4)
    assert lim.cooling_down_for() == pytest.approx(4)
    with lim.slot(10):
        pass
    assert clock.slept == [pytest.approx(4)]
    assert lim.cooling_down_for() == 0


def test_a_wait_longer_than_allowed_raises_with_retry_after(clock: FakeClock) -> None:
    lim = limiter(clock)
    lim.cool_down(30)
    with pytest.raises(ProviderError) as exc:
        with lim.slot(10):
            pytest.fail("must not run")
    assert exc.value.code == "provider_rate_limited"
    assert exc.value.transient
    assert exc.value.retry_after == timedelta(seconds=30)
    assert clock.slept == []


def test_a_failing_request_still_sets_the_gap(clock: FakeClock) -> None:
    lim = limiter(clock)
    with pytest.raises(RuntimeError), lim.slot(10):
        raise RuntimeError("boom")
    with lim.slot(10):
        pass
    assert clock.slept == [pytest.approx(1.0)]


def test_only_one_request_in_flight() -> None:
    lim = ProviderLimiter("Example", 0.0)
    inside = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with lim.slot(5):
            inside.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert inside.wait(5)
        with pytest.raises(ProviderError) as exc, lim.slot(0.05):
            pytest.fail("must not run while another request is in flight")
        assert exc.value.code == "provider_rate_limited"
    finally:
        release.set()
        thread.join(5)
