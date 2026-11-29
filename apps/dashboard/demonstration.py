"""Read presentation-only snapshots. The availability API never uses this file."""

from time import monotonic

from parkvision.demonstration_snapshot import (
    ACTIVE_STATUSES,
    DEMONSTRATION_TTL_SECONDS as DEMO_TTL_SECONDS,
    MAX_SNAPSHOT_BYTES,
    playback_seconds_remaining,
    snapshot_fields,
)

from .state import StateError, read_json, stamp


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
        published_at = stamp(doc["published_at"])
        age = (clock() - published_at).total_seconds()
        if age < 0:
            raise StateError("future_publication")
        remaining = min(
            DEMO_TTL_SECONDS - age, playback_seconds_remaining(doc, monotonic())
        )
        result = snapshot_fields(doc, include_sample=remaining > 0)
        if result["status"] in ACTIVE_STATUSES and remaining > 0:
            # Parsing the image and rows may itself cross the deadline.
            remaining = min(
                remaining,
                DEMO_TTL_SECONDS - (clock() - published_at).total_seconds(),
                playback_seconds_remaining(doc, monotonic()),
            )
    except StateError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise StateError("invalid_demonstration") from exc
    playing = result["status"] in ACTIVE_STATUSES
    if remaining <= 0 and (playing or result["status"] == "starting"):
        result.update(status="stale", pts_seconds=None, slots=[], image_jpeg=None)
    result["valid_for_seconds"] = max(0.0, remaining) if playing else 0
    return result
