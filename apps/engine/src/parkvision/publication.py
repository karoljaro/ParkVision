"""Publication identity, independent of evidence time and optional ML dependencies."""

import json
import re

SCHEMA_VERSION = 2
MAX_EVENT_INDEX = 2**64 - 1
PUBLICATION_KINDS = {"parkvision_live_occupancy", "parkvision_multi_camera"}


def read_document(raw):
    """Strict JSON at file boundaries, including recovery of existing history."""

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return result

    def finite(_):
        raise ValueError("Non-finite JSON value")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=finite)


def event_index(value):
    """Read a canonical uint64 decimal string without a floating point conversion."""
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"0|[1-9][0-9]{0,19}", value)
        or int(value) > MAX_EVENT_INDEX
    ):
        raise ValueError("Invalid publication event_index")
    return int(value)


def identity(snapshot, *, allow_legacy=True):
    """Return the explicit (run, index), or None for an unmodified historical v1.

    None never authorizes inferring an identity from matching journal contents.
    This validates the publication envelope, not the domain-specific payload.
    """
    if not isinstance(snapshot, dict) or snapshot.get("kind") not in PUBLICATION_KINDS:
        raise ValueError("Unsupported publication kind")
    version = snapshot.get("schema_version")
    if type(version) is not int:
        raise ValueError("Unsupported publication schema")
    if version == 1 and allow_legacy:
        if "publication" in snapshot:
            raise ValueError("Legacy publication cannot carry a v2 identity")
        return None
    if version != SCHEMA_VERSION:
        raise ValueError("Unsupported publication schema")
    publication = snapshot.get("publication")
    if not isinstance(publication, dict) or set(publication) != {"run_id", "event_index"}:
        raise ValueError("Invalid publication identity")
    run = publication["run_id"]
    if (
        not isinstance(run, str)
        or not re.fullmatch(r"[0-9a-f]{32}", run)
        or run != snapshot.get("run_id")
    ):
        raise ValueError("Conflicting publication run_id")
    return run, event_index(publication["event_index"])


def identify(snapshot, index):
    """Assign identity before serialization, preserving all evidence fields."""
    if type(index) is not int or not 0 <= index <= MAX_EVENT_INDEX:
        raise ValueError("Publication event_index exhausted or invalid")
    result = {
        **snapshot,
        "schema_version": SCHEMA_VERSION,
        "publication": {"run_id": snapshot["run_id"], "event_index": str(index)},
    }
    identity(result, allow_legacy=False)
    return result


def validate_event(event, snapshot=None, *, allow_legacy=True):
    """Validate the journal envelope and, when supplied, the exact current object."""
    if not isinstance(event, dict) or not isinstance(event.get("snapshot"), dict):
        raise ValueError("Invalid publication journal")
    if not isinstance(event.get("event"), str) or not event["event"]:
        raise ValueError("Invalid publication event type")
    embedded = event["snapshot"]
    result = identity(embedded, allow_legacy=allow_legacy)
    version = event.get("schema_version")
    if type(version) is not int or version != embedded["schema_version"]:
        raise ValueError("Conflicting journal schema")
    if snapshot is not None:
        same = embedded is snapshot or json.dumps(
            embedded, sort_keys=True, allow_nan=False
        ) == json.dumps(snapshot, sort_keys=True, allow_nan=False)
        if identity(snapshot, allow_legacy=allow_legacy) != result or not same:
            raise ValueError("Conflicting journal snapshot")
    if result is None:
        if type(event.get("event_index")) is not int or event["event_index"] < 0:
            raise ValueError("Invalid legacy journal event_index")
    elif event_index(event.get("event_index")) != result[1]:
        raise ValueError("Conflicting journal event_index")
    return result
