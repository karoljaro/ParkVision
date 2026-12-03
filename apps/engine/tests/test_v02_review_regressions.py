"""Independent-review F01-F05: delayed results, floor identity and exports."""

import copy
import inspect
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Lock
from time import sleep

import pytest

from parkvision.domain.temporal_occupancy import (
    SlotObservation,
    StreamKey,
    TemporalPolicy,
    initial_state,
    observe_slot,
)
from parkvision.occupancy.multicamera import (
    AvailabilityRegistry,
    CameraStream,
    ModelPool,
)
from parkvision.spatial.model import to_geojson
from parkvision.spatial.routing import shortest_route, validate_graph
from test_multicamera import fixture_map, ORIGIN
from test_spatial import graph_for


def stream_and_state(process_at=None):
    stream = CameraStream("synthetic-parking", "camera-east", 1, "a" * 64, "review/0")
    key = StreamKey(
        stream.parking_id, stream.camera_id, "slot-01", 1, "a" * 64, stream.session_id
    )
    state = initial_state(key, ORIGIN)
    for sequence in range(3):
        state = observation(state, sequence, "free", process_at=process_at)
    assert state.status == "confirmed"
    return stream, state


def observation(state, sequence, value, *, process_at=None):
    captured = ORIGIN + timedelta(seconds=sequence)
    at = process_at or captured
    partial = value == "unknown"
    row = SlotObservation(
        state.key,
        sequence,
        captured,
        at,
        value,
        "occluded" if partial else None,
        f"review/{sequence}",
        None,
        True,
        visibility="partial" if partial else "clear",
    )
    return observe_slot(state, row, at, TemporalPolicy()).state


def registry(stream):
    result = AvailabilityRegistry(
        fixture_map(),
        {(stream.parking_id, "slot-01"): stream.camera_id},
        clock_domain="controlled_replay",
    )
    result.begin_stream(stream)
    return result


def submit(result, stream, states, bundle, second, *, view="verified"):
    # Also run the same reproductions against the immutable pre-fix API.
    kwargs = (
        {"bundle_sequence": bundle}
        if "bundle_sequence" in inspect.signature(result.observe).parameters
        else {}
    )
    at = ORIGIN + timedelta(seconds=second)
    result.observe(
        stream,
        states,
        view_status=view,
        view_valid_until=ORIGIN + timedelta(seconds=10),
        at=at,
        **kwargs,
    )
    return result.snapshot(at)["confirmed_free"]


def test_f01_omission_preserves_source_watermark_and_allows_fresh_recovery():
    stream, old = stream_and_state()
    held = observation(old, 3, "unknown")
    result = registry(stream)
    assert submit(result, stream, [old], 0, 2) == 1
    assert submit(result, stream, [held], 1, 3) == 0
    assert submit(result, stream, [], 2, 3.5) == 0
    with pytest.raises(ValueError, match="Regressing"):
        submit(result, stream, [old], 3, 4)
    assert result.snapshot(ORIGIN + timedelta(seconds=4))["confirmed_free"] == 0
    fresh = held
    for sequence in (4, 5, 6):
        fresh = observation(fresh, sequence, "free")
    assert fresh.status == "confirmed"
    assert submit(result, stream, [fresh], 4, 6) == 1


def test_f01_equal_processing_times_still_order_by_source_sequence():
    stream, old = stream_and_state(ORIGIN + timedelta(seconds=3))
    held = observation(old, 3, "unknown")
    assert held.updated_at == old.updated_at
    result = registry(stream)
    assert submit(result, stream, [held], 1, 3) == 0
    with pytest.raises(ValueError):
        submit(result, stream, [old], 2, 4)
    assert result.snapshot(ORIGIN + timedelta(seconds=4))["confirmed_free"] == 0


def test_f01_dispatch_order_allows_distinct_updates_at_one_receipt_time():
    stream, old = stream_and_state(ORIGIN + timedelta(seconds=3))
    held = observation(old, 3, "unknown")
    result = registry(stream)
    assert submit(result, stream, [old], 0, 3) == 1
    assert submit(result, stream, [held], 1, 3) == 0


def test_f01_empty_newer_bundle_rejects_pending_job_even_with_newer_source_state():
    stream, old = stream_and_state()
    pending = observation(old, 3, "free")
    result = registry(stream)
    submit(result, stream, [old], 0, 2)
    submit(result, stream, [], 2, 3)
    with pytest.raises(ValueError, match="bundle"):
        submit(result, stream, [pending], 1, 4)
    assert result.snapshot(ORIGIN + timedelta(seconds=4))["confirmed_free"] == 0
    assert submit(result, stream, [observation(pending, 4, "free")], 3, 4) == 1


def test_f01_view_withdrawal_cannot_be_undone_by_reusing_confirmation():
    stream, old = stream_and_state()
    result = registry(stream)
    submit(result, stream, [old], 0, 2)
    assert submit(result, stream, [old], 1, 3, view="unverifiable") == 0
    with pytest.raises(ValueError):
        submit(result, stream, [old], 2, 4)
    assert submit(result, stream, [observation(old, 4, "free")], 3, 4) == 1


@pytest.mark.parametrize("sequence", [-1, True, 1.5])
def test_f01_invalid_bundle_ordinals_leave_state_unchanged(sequence):
    stream, state = stream_and_state()
    result = registry(stream)
    submit(result, stream, [state], 0, 2)
    with pytest.raises(ValueError):
        submit(result, stream, [], sequence, 3)
    assert result.snapshot(ORIGIN + timedelta(seconds=3))["confirmed_free"] == 1


def floor_map():
    data = fixture_map()
    data["areas"][0]["level"] = "ground"
    data["frames"].append({**data["frames"][0], "id": "upper-frame"})
    data["areas"].append(
        {**data["areas"][0], "id": "upper", "frame_id": "upper-frame", "level": "upper"}
    )
    return data


def test_f02_access_on_wrong_floor_is_rejected_even_with_approved_road():
    data = floor_map()
    graph = graph_for(data)
    for node in graph["nodes"]:
        node["area_id"] = "upper"
    graph["edges"][0]["status"] = "operator_approved"
    with pytest.raises(ValueError, match="geometry area"):
        validate_graph(graph, data)
    with pytest.raises(ValueError):
        shortest_route(graph, data, "entry", "synthetic-parking", "slot-01")


def test_f02_explicit_cross_floor_connection_can_reach_correct_access_area():
    data = floor_map()
    graph = graph_for(data)
    graph["nodes"][0]["area_id"] = "upper"
    graph["edges"] = []
    assert shortest_route(graph, data, "entry", "synthetic-parking", "slot-01") is None
    graph["edges"] = [
        {
            "id": "explicit-connection",
            "from": "entry",
            "to": "access",
            "cost": 20,
            "status": "operator_approved",
            "source": "synthetic configured inter-floor connection",
        }
    ]
    assert (
        shortest_route(graph, data, "entry", "synthetic-parking", "slot-01")["cost"]
        == 20
    )


def test_f02_slot_without_polygon_does_not_get_an_invented_area():
    data = floor_map()
    data["features"] = [f for f in data["features"] if f["slot_id"] != "slot-01"]
    graph = graph_for(data)
    for node in graph["nodes"]:
        node["area_id"] = "upper"
    validate_graph(graph, data)


@pytest.mark.parametrize(
    "methods", [("predict", "predict"), ("predict", "predict_frame")]
)
def test_f03_legacy_and_typed_calls_share_one_lock(tmp_path, methods):
    assets = tmp_path / "assets.json"
    assets.write_text("{}")
    active = peak = 0
    lock, start = Lock(), Barrier(2)

    class Model:
        def execute(self, *args, **kwargs):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                sleep(0.03)
                return "ok"
            finally:
                with lock:
                    active -= 1

        predict = predict_frame = execute

    shared = ModelPool(lambda *a, **k: Model()).get(
        assets, backend="probe", device="cpu"
    )

    def call(method):
        start.wait(timeout=5)
        return getattr(shared, method)(None, ())

    with ThreadPoolExecutor(2) as workers:
        assert list(workers.map(call, methods)) == ["ok", "ok"]
    assert peak == 1


def test_f03_legacy_exception_releases_lock_for_typed_call(tmp_path):
    assets = tmp_path / "assets.json"
    assets.write_text("{}")

    class Model:
        def predict(self, *a, **k):
            raise RuntimeError("controlled failure")

        def predict_frame(self, *a, **k):
            return "ok"

    shared = ModelPool(lambda *a, **k: Model()).get(
        assets, backend="probe", device="cpu"
    )
    with pytest.raises(RuntimeError):
        shared.predict(None, ())
    with ThreadPoolExecutor(1) as worker:
        assert worker.submit(shared.predict_frame, None, ()).result(timeout=5) == "ok"


def geographic_map():
    data = fixture_map()
    data["cameras"] = []
    for frame in data["frames"]:
        frame.update(
            kind="geographic",
            units="degree",
            axes="longitude_latitude",
            reference="EPSG:4326",
        )
    for feature in data["features"]:
        feature["coordinates"] = [
            [17 + x / 100000, 51 + y / 100000] for x, y in feature["coordinates"]
        ]
    return data


def test_f04_standalone_geojson_preserves_two_parking_identities_and_map_revision():
    data = geographic_map()
    other = copy.deepcopy(data)
    other["parkings"][0]["id"] = "other"
    for frame in other["frames"]:
        frame["id"] = "other-" + frame["id"]
    for area in other["areas"]:
        area.update(
            id="other-" + area["id"],
            frame_id="other-" + area["frame_id"],
            parking_id="other",
        )
    for feature in other["features"]:
        feature.update(
            id="other-" + feature["id"], area_id="other-" + feature["area_id"]
        )
    for slot in other["slots"]:
        slot["parking_id"] = "other"
    for field in ("parkings", "frames", "areas", "features", "slots"):
        data[field] += other[field]
    data["revision"] = 3
    export = json.loads(json.dumps(to_geojson(data)))
    assert (export["map_id"], export["map_revision"]) == (data["id"], 3)
    identities = set()
    for feature in export["features"]:
        properties = feature["properties"]
        assert (properties["map_id"], properties["map_revision"]) == (data["id"], 3)
        identities.add((properties["parking_id"], properties["slot_id"]))
        assert properties["provenance"]["status"] == "inferred"
    assert len(identities) == 4


def test_f05_open_line_does_not_gain_a_fictitious_closing_segment():
    data = geographic_map()
    data["features"] = [
        {
            **data["features"][0],
            "kind": "lane",
            "shape": "LineString",
            "slot_id": None,
            "coordinates": [[-170, 0], [-80, 1], [10, 2], [100, 3], [170, 4]],
        }
    ]
    assert (
        to_geojson(data)["features"][0]["geometry"]["coordinates"]
        == data["features"][0]["coordinates"]
    )


@pytest.mark.parametrize(
    "shape,points",
    [
        ("LineString", [[170, 0], [-170, 1]]),
        ("Polygon", [[-170, 0], [-80, 10], [10, 15], [100, 10], [170, 0]]),
    ],
)
def test_f05_actual_or_polygon_closing_antimeridian_crossing_is_rejected(shape, points):
    data = geographic_map()
    data["features"] = [
        {
            **data["features"][0],
            "kind": "boundary",
            "shape": shape,
            "slot_id": None,
            "coordinates": points,
        }
    ]
    with pytest.raises(ValueError, match="antimeridian"):
        to_geojson(data)
