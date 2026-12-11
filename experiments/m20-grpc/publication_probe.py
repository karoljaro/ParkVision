"""Fault injection against unchanged accepted LiveOutput, never a transport mock."""

import argparse, copy, json, pathlib, tempfile, uuid
from unittest.mock import patch
from parkvision.capture.occupancy_output import LiveOutput

ap = argparse.ArgumentParser()
ap.add_argument("--snapshot", required=True)
a = ap.parse_args()
template = json.loads(pathlib.Path(a.snapshot).read_bytes())
run = uuid.uuid4().hex
root = pathlib.Path(tempfile.mkdtemp(prefix="pv-m20-publication-"))


def sample(index, run_id=run):
    s = copy.deepcopy(template)
    s["run_id"] = run_id
    s["publication"] = {"run_id": run_id, "event_index": str(index)}
    return {
        "schema_version": 2,
        "event": "stopped",
        "event_index": str(index),
        "snapshot": s,
    }, s


results = []
with LiveOutput(root) as out:
    e, s = sample(0)
    out.publish(e, s)
    original = (root / "snapshot.json").read_bytes()
    e, s = sample(1)
    try:
        with patch(
            "parkvision.capture.occupancy_output.os.replace",
            side_effect=OSError("injected before replace"),
        ):
            out.publish(e, s)
    except OSError:
        pass
    else:
        raise AssertionError("missing failure")
    assert (root / "snapshot.json").read_bytes() == original
    assert len((root / "events.jsonl").read_bytes().splitlines()) == 2
    try:
        e, s = sample(2)
        out.publish(e, s)
    except ValueError:
        pass
    else:
        raise AssertionError("failed writer continued")
    results.append(
        {
            "scenario": "write_ahead_is_not_replace_and_writer_is_failstop",
            "status": "PASS",
            "current": "0",
            "journal_last": "1",
        }
    )
new = uuid.uuid4().hex
with LiveOutput(root) as out:
    e, s = sample(0, new)
    out.publish(e, s)
assert json.loads((root / "snapshot.json").read_bytes())["publication"]["run_id"] == new
results.append({"scenario": "new_run_does_not_certify_old_run_tail", "status": "PASS"})
root2 = pathlib.Path(tempfile.mkdtemp(prefix="pv-m20-skip-"))
run2 = uuid.uuid4().hex
with LiveOutput(root2) as out:
    for i in range(3):
        e, s = sample(i, run2)
        out.publish(e, s)
assert len((root2 / "events.jsonl").read_bytes().splitlines()) == 3
assert (
    json.loads((root2 / "snapshot.json").read_bytes())["publication"]["event_index"]
    == "2"
)
results.append(
    {
        "scenario": "skipped_snapshot_bytes_not_available_in_current_file",
        "status": "PASS",
        "note": "Successor same-run supports program-order completion under trusted failstop writer, not retained original intermediate bytes or complete observations.",
    }
)
print(
    json.dumps(
        {
            "tests": results,
            "scope": "New synthetic identity on full actual payload; unchanged accepted writer with a real filesystem and injected replace failure.",
        },
        indent=2,
    )
)
