"""Read presentation-only snapshots. The availability API never uses this file."""

from parkvision.demonstration_snapshot import (
    ACTIVE_STATUSES,
    MAX_SNAPSHOT_BYTES,
    snapshot_fields,
)

from .state import StateError, read_json, stamp

DEMO_TTL_SECONDS = 8


def read_demonstration(path, clock):
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_SNAPSHOT_BYTES + 1)
    except FileNotFoundError as exc:
        raise StateError("demonstration_missing", 404) from exc
    except OSError as exc:
        raise StateError("demonstration_unreadable", 503) from exc
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise StateError("invalid_demonstration")
    doc = read_json(raw)
    try:
        if not isinstance(doc, dict):
            raise ValueError("Expected a demonstration object")
        age = (clock() - stamp(doc["published_at"])).total_seconds()
        if age < 0:
            raise StateError("future_publication")
        result = snapshot_fields(doc, include_sample=age < DEMO_TTL_SECONDS)
    except StateError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise StateError("invalid_demonstration") from exc
    playing = result["status"] in ACTIVE_STATUSES
    if age >= DEMO_TTL_SECONDS and (playing or result["status"] == "starting"):
        result["status"] = "stale"
    result["valid_for_seconds"] = max(0.0, DEMO_TTL_SECONDS - age) if playing else 0
    return result
