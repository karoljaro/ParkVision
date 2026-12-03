"""F01-R1: prior view expiry is a barrier even without a snapshot poll."""

from datetime import timedelta
import pytest
from test_v02_review_regressions import stream_and_state, registry, observation
from test_multicamera import ORIGIN


def at(n):
    return ORIGIN + timedelta(seconds=n)


def setup():
    stream, old = stream_and_state()
    result = registry(stream)
    result.observe(
        stream,
        [old],
        bundle_sequence=0,
        view_status="verified",
        view_valid_until=at(3),
        at=at(2),
    )
    assert result.snapshot(at(2))["confirmed_free"] == 1
    return result, stream, old


@pytest.mark.parametrize("poll", [False, True])
@pytest.mark.parametrize("fresh", [False, True])
def test_f01_r1_expired_view_requires_new_occupancy_observation(poll, fresh):
    result, stream, old = setup()
    if poll:
        assert result.snapshot(at(3))["confirmed_free"] == 0
    state = observation(old, 4, "free") if fresh else old
    if fresh:
        result.observe(
            stream,
            [state],
            bundle_sequence=1,
            view_status="verified",
            view_valid_until=at(6),
            at=at(4),
        )
    else:
        with pytest.raises(ValueError, match="Regressing"):
            result.observe(
                stream,
                [state],
                bundle_sequence=1,
                view_status="verified",
                view_valid_until=at(6),
                at=at(4),
            )
    assert result.snapshot(at(4))["confirmed_free"] == int(fresh)


def test_f01_r1_failed_renewal_does_not_consume_dispatch_or_receipt_clock():
    result, stream, old = setup()
    with pytest.raises(ValueError):
        result.observe(
            stream,
            [old],
            bundle_sequence=100,
            view_status="verified",
            view_valid_until=at(6),
            at=at(5),
        )
    result.observe(
        stream,
        [observation(old, 4, "free")],
        bundle_sequence=1,
        view_status="verified",
        view_valid_until=at(6),
        at=at(4),
    )
    assert result.snapshot(at(4))["confirmed_free"] == 1


@pytest.mark.parametrize("renew_at,allowed", [(2.5, True), (3, False)])
def test_f01_r1_continuous_renewal_and_exclusive_expiry_boundary(renew_at, allowed):
    result, stream, old = setup()
    if allowed:
        result.observe(
            stream,
            [old],
            bundle_sequence=1,
            view_status="verified",
            view_valid_until=at(6),
            at=at(renew_at),
        )
    else:
        with pytest.raises(ValueError):
            result.observe(
                stream,
                [old],
                bundle_sequence=1,
                view_status="verified",
                view_valid_until=at(6),
                at=at(renew_at),
            )
    assert result.snapshot(at(renew_at))["confirmed_free"] == int(allowed)
