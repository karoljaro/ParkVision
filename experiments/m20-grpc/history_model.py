"""Isolated M2.0 history arithmetic experiment. No production worker or database writes."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json

# Half-open observed intervals; expected answers independent of publication count.
# Arrival t=3 renews valid evidence, t=7 supersedes free, t=10 expires;
# source gap [12,15), revision switch at 18 cannot inherit old free.
intervals = [
    (0, 7, "free", 1),
    (7, 10, "occupied", 1),
    (10, 12, "stale", 1),
    (12, 15, "gap", 1),
    (15, 18, "free", 1),
    (18, 25, "unknown", 2),
]
sums = {
    k: sum(b - a for a, b, state, _ in intervals if state == k)
    for k in ["free", "occupied", "stale", "gap", "unknown"]
}
assert sums == {"free": 10, "occupied": 3, "stale": 2, "gap": 3, "unknown": 7}
assert sum(sums.values()) == 25
assert (sums["free"] + sums["occupied"]) / 25 == 0.52
# UTC bucket boundaries disambiguate duplicated local autumn hour.
z = ZoneInfo("Europe/Warsaw")
fall = [datetime(2026, 10, 25, h, tzinfo=timezone.utc).astimezone(z) for h in range(4)]
assert fall[0].hour == fall[1].hour == 2 and fall[0].utcoffset() != fall[1].utcoffset()


def day_hours(y, m, d):
    a = datetime(y, m, d, tzinfo=z)
    b = a + timedelta(days=1)
    return (
        b.astimezone(timezone.utc) - a.astimezone(timezone.utc)
    ).total_seconds() / 3600


assert day_hours(2026, 3, 29) == 23 and day_hours(2026, 10, 25) == 25
print(
    json.dumps(
        {
            "status": "PASS",
            "hand_derived_durations_seconds": sums,
            "coverage": 0.52,
            "free_share_of_configured_time": 0.4,
            "free_share_of_observed_time": 10 / 13,
            "spring_hours": 23,
            "autumn_hours": 25,
            "scope": "Arithmetic oracle, not implementation validation or complete aggregation prototype",
        },
        indent=2,
    )
)
