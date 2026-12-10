"""PI-01: every persisted runtime envelope must validate before another write."""

import copy
import json

import pytest

from parkvision.capture.occupancy_output import LiveOutput
from parkvision.publication import identify, identity

RUN = "a" * 32
KINDS = ("parkvision_multi_camera", "parkvision_live_occupancy")


def pair(index=0, run=RUN, *, kind=KINDS[0], version=2):
    snapshot = {"schema_version": 1, "kind": kind, "run_id": run}
    if version == 2:
        snapshot = identify(snapshot, index)
    event = {
        "schema_version": version,
        "event": "heartbeat",
        "event_index": str(index) if version == 2 else index,
        "snapshot": snapshot,
    }
    return event, snapshot


def corrupt(snapshot, mutation):
    snapshot = copy.deepcopy(snapshot)
    if mutation == "unknown_kind":
        snapshot["kind"] = "unrecognized_runtime"
    elif mutation == "missing_kind":
        del snapshot["kind"]
    else:
        snapshot = {}
    return snapshot


def artifact_bytes(directory):
    return [(directory / name).read_bytes() for name in ("events.jsonl", "snapshot.json")]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("artifact", ["journal", "snapshot", "both"])
@pytest.mark.parametrize("mutation", ["unknown_kind", "missing_kind", "empty_object"])
def test_corrupt_envelope_rejects_every_attempt_without_writing(
    tmp_path, kind, version, artifact, mutation
):
    event, snapshot = pair(kind=kind, version=version)
    if artifact in {"journal", "both"}:
        event["snapshot"] = corrupt(event["snapshot"], mutation)
        if mutation == "empty_object":
            event = {}
    if artifact in {"snapshot", "both"}:
        snapshot = corrupt(snapshot, mutation)
    (tmp_path / "events.jsonl").write_text(json.dumps(event) + "\n")
    (tmp_path / "snapshot.json").write_text(json.dumps(snapshot) + "\n")
    before = artifact_bytes(tmp_path)

    for _ in range(2):  # Also repeat after reopening the writer.
        with LiveOutput(tmp_path) as writer:
            for _ in range(2):
                with pytest.raises(ValueError):
                    writer.publish(*pair(run="b" * 32, kind=kind))
                assert artifact_bytes(tmp_path) == before
                assert not list(tmp_path.glob(".snapshot.*.tmp"))


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("mutation", ["unknown_kind", "missing_kind"])
def test_corrupt_kind_in_both_artifacts_cannot_allow_reused_run_index(
    tmp_path, kind, mutation
):
    with LiveOutput(tmp_path) as writer:
        writer.publish(*pair(kind=kind))
    event = json.loads((tmp_path / "events.jsonl").read_bytes())
    event["snapshot"] = corrupt(event["snapshot"], mutation)
    (tmp_path / "events.jsonl").write_text(json.dumps(event) + "\n")
    (tmp_path / "snapshot.json").write_text(json.dumps(event["snapshot"]))
    before = artifact_bytes(tmp_path)
    with LiveOutput(tmp_path) as writer:
        for _ in range(2):
            with pytest.raises(ValueError):
                writer.publish(*pair(kind=kind))
            assert artifact_bytes(tmp_path) == before


@pytest.mark.parametrize("position", [0, 1, 2])
def test_empty_record_is_rejected_at_every_history_position(tmp_path, position):
    records = [pair(0)[0], pair(1)[0]]
    records.insert(position, {})
    before = "".join(json.dumps(event) + "\n" for event in records).encode()
    (tmp_path / "events.jsonl").write_bytes(before)
    with LiveOutput(tmp_path) as writer:
        for _ in range(2):
            with pytest.raises(ValueError):
                writer.publish(*pair(run="b" * 32))
    assert (tmp_path / "events.jsonl").read_bytes() == before
    assert not (tmp_path / "snapshot.json").exists()


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("v2_history", [False, True])
def test_recognized_legacy_remains_readable_without_assigned_identity(
    tmp_path, kind, v2_history
):
    legacy, snapshot = pair(run="historical-v1", kind=kind, version=1)
    prefix = (json.dumps(legacy) + "\n").encode()
    (tmp_path / "events.jsonl").write_bytes(prefix)
    (tmp_path / "snapshot.json").write_text(json.dumps(snapshot))
    if v2_history:
        with LiveOutput(tmp_path) as writer:
            writer.publish(*pair(kind=kind))
    with LiveOutput(tmp_path) as writer:
        writer.publish(*pair(run="b" * 32, kind=kind))
    records = [json.loads(line) for line in (tmp_path / "events.jsonl").read_bytes().splitlines()]
    assert (tmp_path / "events.jsonl").read_bytes().startswith(prefix)
    assert records[0] == legacy
    assert identity(records[0]["snapshot"]) is None
    assert "publication" not in records[0]["snapshot"]
    assert identity(json.loads((tmp_path / "snapshot.json").read_bytes())) == ("b" * 32, 0)
