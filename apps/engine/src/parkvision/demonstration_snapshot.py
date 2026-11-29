"""The shared envelope for recorded occupancy snapshots and the local reader."""

import re
from functools import cache
from math import inf
from pathlib import Path
from uuid import UUID

DEMONSTRATION_KIND = "parkvision_recorded_demonstration"
DEMONSTRATION_TTL_SECONDS = 8
MAX_SNAPSHOT_BYTES = 2_000_000
ACTIVE_STATUSES = {"streaming", "degraded"}
STATUSES = ACTIVE_STATUSES | {"starting", "eof", "stopped", "error"}


@cache
def _boot_id():
    return UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()).hex


def playback_clock_id():
    """Identify the Linux boot and monotonic clock namespace shared by local readers."""
    return f"{_boot_id()}:{Path('/proc/self/ns/time').stat().st_ino}"


def playback_seconds_remaining(doc, now):
    """Return the hard paced lifetime on this clock, or infinity for legacy/offline."""
    if "playback_deadline" not in doc:
        return inf
    deadline = doc["playback_deadline"]
    if not isinstance(deadline, dict) or doc.get("status") not in ACTIVE_STATUSES:
        raise ValueError("Invalid demonstration playback deadline")
    clock_id = deadline.get("clock_id")
    expires = deadline.get("monotonic_seconds")
    if (
        not isinstance(clock_id, str)
        or not re.fullmatch(r"[0-9a-f]{32}:[0-9]{1,20}", clock_id)
        or type(expires) not in (int, float)
        or not 0 <= expires <= 10**12
    ):
        raise ValueError("Invalid demonstration playback deadline")
    try:
        same_clock = clock_id == playback_clock_id()
    except OSError, ValueError:
        same_clock = False
    return expires - now if same_clock else 0


def display_text(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 160
        or value != value.strip()
        or not value.isprintable()
        or "<" in value
        or ">" in value
    ):
        raise ValueError("Invalid demonstration display text")
    return value


def video_basename(value):
    value = display_text(value)
    if value in {".", ".."} or any(separator in value for separator in "/\\:"):
        raise ValueError("Expected a demonstration video basename")
    return value


def sha256_digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Expected a demonstration SHA-256")
    return value


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w.:-]{1,160}", value):
        raise ValueError("Invalid demonstration identifier")
    return value


def _reason(value):
    if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,79}", value):
        return value
    return None


def _detection_ids(value):
    if not isinstance(value, list) or any(
        type(i) is not int or not 0 <= i < 2**53 for i in value
    ):
        raise ValueError("Invalid demonstration detection IDs")
    return value


def _slot(row):
    raw = row["raw"]
    estimate, temporal = row["estimate"], row["temporal"]
    probability = row["p_occupied"]
    if (
        raw not in ("free", "occupied", "unknown")
        or estimate not in ("free", "occupied", "unknown")
        or temporal not in ("stable", "held", "unknown", "stale")
        or (temporal in ("stable", "held")) != (estimate != "unknown")
        or (
            probability is not None
            and (type(probability) not in (float, int) or not 0 <= probability <= 1)
        )
    ):
        raise ValueError("Invalid demonstration slot state")
    return {
        "id": display_text(row["id"]),
        "label": display_text(row["label"]),
        "raw": raw,
        "reason": _reason(row["reason"]),
        "estimate": estimate,
        "temporal": temporal,
        "p_occupied": probability,
        "assigned": _detection_ids(row["assigned"]),
        "competing": _detection_ids(row["competing"]),
        "uncertain": _detection_ids(row.get("uncertain", [])),
        "tracked": _detection_ids(row.get("tracked", [])),
        "occluders": _detection_ids(row["occluders"]),
    }


def snapshot_fields(doc, *, include_sample=True):
    """Validate and allowlist one snapshot. Expiry is computed by the reader."""
    if (
        not isinstance(doc, dict)
        or type(doc.get("schema_version")) is not int
        or doc["schema_version"] != 1
        or doc.get("kind") != DEMONSTRATION_KIND
        or doc.get("camera_integrity") != "unverifiable"
        or doc.get("status") not in STATUSES
    ):
        raise ValueError("Invalid demonstration envelope")
    profile = doc.get("detector_profile", "standard")
    if profile not in ("standard", "compact"):
        raise ValueError("Invalid demonstration detector profile")

    playing = doc["status"] in ACTIVE_STATUSES
    result = {
        "schema_version": 1,
        "kind": DEMONSTRATION_KIND,
        "run_id": _identifier(doc["run_id"]),
        "backend": _identifier(doc["backend"]),
        "detector_profile": profile,
        "device": _identifier(doc["device"]) if "device" in doc else None,
        "status": doc["status"],
        "reason": _reason(doc.get("reason")),
        "camera_integrity": "unverifiable",
        "published_at": doc["published_at"],
        "pts_seconds": None,
        "slots": [],
        "image_jpeg": None,
    }
    for name, parse in (
        ("camera", display_text),
        ("video", video_basename),
        ("video_sha256", sha256_digest),
        ("draft_sha256", sha256_digest),
    ):
        value = doc[name]
        result[name] = parse(value) if playing or value is not None else None

    if playing and include_sample:
        image = doc["image_jpeg"]
        pts = doc["pts_seconds"]
        slots = doc["slots"]
        if (
            type(pts) not in (int, float)
            or not 0 <= pts <= 10**12
            or not isinstance(image, str)
            or not re.fullmatch(r"/9j/[A-Za-z0-9+/]*={0,2}", image, re.ASCII)
            or len(image) % 4
            or not isinstance(slots, list)
            or not slots
        ):
            raise ValueError("Invalid demonstration sample")
        projected = [_slot(row) for row in slots]
        if len({row["id"] for row in projected}) != len(projected):
            raise ValueError("Duplicate demonstration slot ID")
        result.update(slots=projected, pts_seconds=pts, image_jpeg=image)
    return result
