import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from apps.dashboard import demonstration as demo_reader
from apps.dashboard.demonstration import read_demonstration
from apps.dashboard.__main__ import DashboardServer
from apps.dashboard.state import StateError, read_snapshot
from apps.engine.tests.test_demonstration import Model, _make_inputs
from parkvision import demonstration as demo_engine
from parkvision.capture.occupancy_output import DemonstrationOutput
from parkvision.demonstration import demonstrate_video
from parkvision.demonstration_snapshot import MAX_SNAPSHOT_BYTES, playback_clock_id

NOW = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)


def example():
    return {
        "schema_version": 1,
        "kind": "parkvision_recorded_demonstration",
        "run_id": "run-1",
        "camera": "Collingwood Downtown",
        "video": "video.mp4",
        "backend": "acpds-rcnn",
        "device": "cuda:0",
        "camera_integrity": "unverifiable",
        "video_sha256": "a" * 64,
        "draft_sha256": "b" * 64,
        "published_at": NOW.isoformat(),
        "status": "streaming",
        "pts_seconds": 42,
        "image_jpeg": "/9j/abcd",
        "slots": [
            {
                "id": "slot-1",
                "label": "R06",
                "raw": "free",
                "estimate": "free",
                "temporal": "stable",
                "reason": None,
                "p_occupied": 0.0,
                "assigned": [],
                "competing": [],
                "occluders": [],
                "confirmed_available": True,
            }
        ],
        "availability_counts": {"confirmed_free": 200},
    }


def test_demonstration_api_drops_availability_and_rejects_live_schema(tmp_path):
    path = tmp_path / "demonstration.json"
    data = example()
    path.write_text(json.dumps(data))
    result = read_demonstration(path, lambda: NOW)
    assert result["camera"] == "Collingwood Downtown"
    assert result["slots"][0]["estimate"] == "free"
    assert "confirmed_available" not in result["slots"][0]
    assert "availability_counts" not in result
    with pytest.raises(StateError, match="unsupported_snapshot_schema"):
        read_snapshot(path)
    data["kind"] = "parkvision_live_occupancy"
    path.write_text(json.dumps(data))
    with pytest.raises(StateError, match="invalid_demonstration"):
        read_demonstration(path, lambda: NOW)


@pytest.mark.parametrize(
    "status, seconds, expected",
    [
        ("streaming", 8, "stale"),
        ("starting", 8, "stale"),
        ("eof", 1, "eof"),
        ("stopped", 1, "stopped"),
        ("error", 1, "error"),
    ],
)
def test_no_image_or_estimates_after_terminal_state_or_exclusive_ttl(
    tmp_path, status, seconds, expected
):
    path = tmp_path / "demonstration.json"
    path.write_text(json.dumps({**example(), "status": status}))
    result = read_demonstration(path, lambda: NOW + timedelta(seconds=seconds))
    assert result["status"] == expected and result["valid_for_seconds"] == 0
    assert result["slots"] == [] and result["image_jpeg"] is None


def test_paced_validity_uses_earliest_deadline_and_rejects_other_clock(
    tmp_path, monkeypatch
):
    path = tmp_path / "demonstration.json"
    now = 99.5
    monkeypatch.setattr(demo_reader, "monotonic", lambda: now)
    deadline = {"clock_id": playback_clock_id(), "monotonic_seconds": 100}
    doc = {**example(), "playback_deadline": deadline}
    path.write_text(json.dumps(doc))
    assert read_demonstration(path, lambda: NOW)["valid_for_seconds"] == 0.5
    assert (
        read_demonstration(path, lambda: NOW + timedelta(seconds=7.75))[
            "valid_for_seconds"
        ]
        == 0.25
    )

    now = 100
    stale = read_demonstration(path, lambda: NOW)
    assert stale["status"] == "stale" and stale["valid_for_seconds"] == 0
    assert (
        stale["image_jpeg"] is None
        and stale["slots"] == []
        and stale["pts_seconds"] is None
    )

    now = 99.5
    deadline["clock_id"] = "0" * 32 + ":1"
    path.write_text(json.dumps(doc))
    assert read_demonstration(path, lambda: NOW)["status"] == "stale"
    deadline["monotonic_seconds"] = "100"
    path.write_text(json.dumps(doc))
    with pytest.raises(StateError, match="invalid_demonstration"):
        read_demonstration(path, lambda: NOW)


def test_reader_rechecks_paced_deadline_after_validation(tmp_path, monkeypatch):
    path = tmp_path / "demonstration.json"
    deadline = {"clock_id": playback_clock_id(), "monotonic_seconds": 100}
    path.write_text(json.dumps({**example(), "playback_deadline": deadline}))
    ticks = iter([99.5, 100])
    monkeypatch.setattr(demo_reader, "monotonic", lambda: next(ticks))
    stale = read_demonstration(path, lambda: NOW)
    assert stale["status"] == "stale" and stale["valid_for_seconds"] == 0
    assert (
        stale["image_jpeg"] is None
        and stale["slots"] == []
        and stale["pts_seconds"] is None
    )


def test_api_rejects_overdue_snapshot_during_atomic_replace_on_final_sample(
    tmp_path, monkeypatch
):
    inputs = _make_inputs(tmp_path, frames=2)
    path = inputs["directory"] / "demonstration.json"
    now = 0.0
    observations = []

    def advance(seconds):
        nonlocal now
        now += seconds

    class NearDeadline(Model):
        def predict(self, frame, projections):
            if frame.sequence == 1:
                advance(7.75)
            return super().predict(frame, projections)

    original_replace = os.replace

    def replace(staged, target):
        doc = json.loads(staged.read_bytes())
        if target == path and doc["pts_seconds"] == 1:
            assert now == pytest.approx(8.75)
            assert doc["playback_deadline"]["monotonic_seconds"] == 9
            advance(0.5)
            original_replace(staged, target)
            almost_new = datetime.fromisoformat(doc["published_at"]) + timedelta(
                seconds=0.5
            )
            observations.append(read_demonstration(path, lambda: almost_new))
        else:
            original_replace(staged, target)

    monkeypatch.setattr(demo_engine, "monotonic", lambda: now)
    monkeypatch.setattr(demo_engine, "sleep", advance)
    monkeypatch.setattr(demo_reader, "monotonic", lambda: now)
    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(RuntimeError, match="playback_late"):
        demonstrate_video(**inputs, model_loader=NearDeadline, pace=True)
    [raced] = observations
    assert now == pytest.approx(9.25) and raced["status"] == "stale"
    assert (
        raced["valid_for_seconds"] == 0
        and raced["image_jpeg"] is None
        and raced["slots"] == []
    )
    assert raced["pts_seconds"] is None
    terminal = read_demonstration(path, lambda: datetime.now(timezone.utc))
    assert terminal["status"] == "error" and terminal["reason"] == "playback_late"
    assert terminal["image_jpeg"] is None and terminal["slots"] == []
    (journal,) = (path.parent / "demonstration-runs").glob("*.jsonl")
    assert [
        json.loads(line)["status"] for line in journal.read_text().splitlines()
    ] == ["starting", "streaming", "streaming", "error"]


def test_engine_and_api_share_text_contract(tmp_path):
    inputs = _make_inputs(
        tmp_path, camera_name="Parking A/B – wjazd", label="R01 / A & B"
    )
    directory = inputs["directory"]
    snapshot = directory / "demonstration.json"
    active = []

    class Watch(Model):
        def predict(self, frame, projections):
            current = json.loads(snapshot.read_bytes())
            projected = read_demonstration(
                snapshot, lambda: datetime.fromisoformat(current["published_at"])
            )
            if projected["image_jpeg"]:
                active.append(projected)
            return super().predict(frame, projections)

    demonstrate_video(**inputs, model_loader=Watch)
    assert len(active) == 5
    assert active[-1]["camera"] == "Parking A/B – wjazd"
    assert active[-1]["slots"][0]["label"] == "R01 / A & B"
    assert not active[-1]["slots"][0]["uncertain"]


def test_demo_withdrawal_blocked_by_filesystem_still_expires(tmp_path, monkeypatch):
    snapshot = tmp_path / "demonstration.json"
    snapshot.write_text(json.dumps(example()))
    (tmp_path / "demonstration-runs").touch()
    unlink = Path.unlink

    def unremovable(path, *args, **kwargs):
        if path == snapshot:
            raise PermissionError("snapshot cannot be removed")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unremovable)
    with pytest.raises(OSError, match="remains subject to the dashboard TTL"):
        DemonstrationOutput(tmp_path, "a" * 32)
    assert read_demonstration(snapshot, lambda: NOW)["status"] == "streaming"
    end = read_demonstration(snapshot, lambda: NOW + timedelta(seconds=8))
    assert end["status"] == "stale"
    assert end["image_jpeg"] is None and end["slots"] == []


def test_operator_http_routes_start_without_engine_installation(tmp_path):
    try:
        server = DashboardServer(0, tmp_path)
    except PermissionError:
        pytest.skip("Local sockets are blocked in this execution context")
    server.server_close()
    result = subprocess.run(
        [
            sys.executable,
            "-E",
            "-S",
            "-B",
            "-c",
            """
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from apps.dashboard.__main__ import DashboardServer
import sys

with DashboardServer(0, Path(sys.argv[1])) as server:
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        for path, status in [('/', 200), ('/api/v1/health', 200),
                             ('/api/v1/status', 404), ('/api/v1/demonstration', 503)]:
            connection.request('GET', path)
            response = connection.getresponse()
            assert response.status == status, (path, response.status)
            if path == '/api/v1/demonstration':
                assert b'demonstration_engine_unavailable' in response.read()
            else:
                response.read()
        connection.close()
        assert 'parkvision' not in sys.modules
    finally:
        server.shutdown()
        worker.join()
            """,
            str(tmp_path),
        ],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        timeout=12,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("text", ["<script>", "camera\ninput", "a" * 161])
def test_reader_rejects_unsafe_or_excessive_display_text(tmp_path, text):
    path = tmp_path / "demonstration.json"
    path.write_text(json.dumps({**example(), "camera": text}))
    with pytest.raises(StateError, match="invalid_demonstration"):
        read_demonstration(path, lambda: NOW)


@pytest.mark.parametrize(
    "text", ["../video.mp4", "a\\video.mp4", "https://localhost/video.mp4"]
)
def test_reader_requires_video_basename(tmp_path, text):
    path = tmp_path / "demonstration.json"
    path.write_text(json.dumps({**example(), "video": text}))
    with pytest.raises(StateError, match="invalid_demonstration"):
        read_demonstration(path, lambda: NOW)


def test_reader_and_publisher_enforce_snapshot_limit(tmp_path):
    snapshot = tmp_path / "demonstration.json"
    snapshot.write_bytes(b" " * (MAX_SNAPSHOT_BYTES + 1))
    with pytest.raises(StateError, match="invalid_demonstration"):
        read_demonstration(snapshot, lambda: NOW)
    run_id = "a" * 32
    with DemonstrationOutput(tmp_path, run_id) as output:
        with pytest.raises(ValueError, match="size limit"):
            output.publish({"test": True}, {"jpeg": "a" * MAX_SNAPSHOT_BYTES})
    assert (tmp_path / "demonstration-runs" / f"{run_id}.jsonl").read_bytes() == b""
    assert snapshot.stat().st_size == MAX_SNAPSHOT_BYTES + 1


def test_demo_csp_uses_resolved_route_with_or_without_query(tmp_path):
    try:
        server = DashboardServer(0, tmp_path)
    except PermissionError:
        pytest.skip("Local sockets are blocked in this execution context")
    with server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        try:
            for path in (
                "/demo",
                "/demo?",
                "/demo?lang=pl",
                "/demo?name=A%2FB&view=slots",
            ):
                client.request("GET", path)
                response = client.getresponse()
                assert response.status == 200
                assert "img-src 'self' data:" in response.getheader(
                    "Content-Security-Policy"
                )
                assert b'id="frame"' in response.read()
            client.request("GET", "/")
            response = client.getresponse()
            assert response.status == 200
            assert "data:" not in response.getheader("Content-Security-Policy")
        finally:
            client.close()
            server.shutdown()
            thread.join()


def test_tracked_detection_remains_visible_in_snapshot_projection(tmp_path):
    path = tmp_path / "demonstration.json"
    doc = example()
    doc["slots"][0].update(
        raw="unknown",
        reason="tracked_vehicle_leaving_slot",
        estimate="occupied",
        temporal="held",
        tracked=[0],
    )
    path.write_text(json.dumps(doc))
    row = read_demonstration(path, lambda: NOW)["slots"][0]
    assert row["tracked"] == [0]
    assert row["reason"] == "tracked_vehicle_leaving_slot"
    assert row["estimate"] == "occupied" and row["temporal"] == "held"
