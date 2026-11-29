"""Identifiers shared by configuration, runtime and publication readers."""

import re

DOMAIN_ID_MAX = 160
REQUESTED_SESSION_MAX = 205
SESSION_SEGMENT_MAX = 120
EFFECTIVE_SESSION_MAX = REQUESTED_SESSION_MAX + 32 + 2 + 12
MAX_GENERATION = 10**12 - 1


def domain_id(value: object, field: str) -> str:
    """Validate an opaque, case-sensitive ID without normalization."""
    return _printable_id(value, field, DOMAIN_ID_MAX)


def _printable_id(value: object, field: str, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= maximum
        or value != value.strip()
        or not value.isprintable()
    ):
        raise ValueError(
            f"{field} must be 1–{maximum} printable characters without edge whitespace"
        )
    return value


def requested_session_id(value: object) -> str:
    value = _printable_id(value, "Requested session ID", REQUESTED_SESSION_MAX)
    if not all(
        1 <= len(part) <= SESSION_SEGMENT_MAX and part.strip()
        for part in value.split("/")
    ):
        raise ValueError(
            f"Requested session ID must be at most {REQUESTED_SESSION_MAX} characters "
            f"with nonempty slash-separated segments of at most {SESSION_SEGMENT_MAX}"
            " characters"
        )
    return value


def effective_session_id(requested: str, run_id: str, generation: int) -> str:
    if type(generation) is not int or not 0 <= generation <= MAX_GENERATION:
        raise ValueError("Invalid session generation")
    # The requested ID is validated on intake and the producer owns run_id.
    return f"{requested}/{run_id}/{generation}"


def read_session_id(value: object, run_id: object) -> str:
    """Read the effective session ID written to a v1 publication."""
    if not isinstance(run_id, str) or not re.fullmatch(r"[\w.:-]{1,160}", run_id):
        raise ValueError("Invalid run ID")
    if not isinstance(value, str) or len(value) > EFFECTIVE_SESSION_MAX:
        raise ValueError("Invalid effective session ID")
    parts = value.rsplit("/", 2)
    if (
        len(parts) != 3
        or parts[1] != run_id
        or not re.fullmatch(r"[0-9]{1,12}", parts[2])
    ):
        raise ValueError("Invalid effective session ID")
    requested, _, generation = parts
    try:
        return requested_session_id(requested)
    except ValueError:
        # Older runners could publish space-only interior segments. Limit this
        # read-only exception to IDs the v1 producer and reader both allowed.
        if (
            len(value) <= 240
            and re.fullmatch(r"[0-9a-f]{32}", run_id)
            and generation == str(int(generation))
            and requested == requested.strip()
            and all(
                re.fullmatch(r"[\w .:-]{1,120}", segment)
                for segment in requested.split("/")
            )
        ):
            return requested
        raise
