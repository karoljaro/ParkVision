from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from time import sleep

import pytest

from parkvision.configuration import load_configuration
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
from parkvision.spatial.model import map_from_camera, validate_map

ORIGIN = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)


def fixture_map():
    config = load_configuration(
        Path(__file__).parents[1] / "examples/parking-setup-v1.json"
    )
    frame = {
        "id": "pixels",
        "kind": "image",
        "units": "pixel",
        "axes": "x_right_y_down",
        "reference": "synthetic",
    }
    data = map_from_camera(
        config,
        "camera-east",
        "a" * 64,
        map_id="two-cameras",
        area_id="east",
        frame=frame,
    )
    other = map_from_camera(
        config,
        "camera-west",
        "a" * 64,
        map_id="two-cameras",
        area_id="west",
        frame={**frame, "id": "west-pixels"},
    )
    data["cameras"] += other["cameras"]
    data["frames"] += other["frames"]
    data["areas"] += other["areas"]
    # One physical place has two views; it still has only one map polygon.
    validate_map(data)
    return data


def confirmed(stream, slot, state="free", *, demonstration=False):
    key = StreamKey(
        stream.parking_id,
        stream.camera_id,
        slot,
        stream.configuration_revision,
        stream.configuration_sha256,
        stream.session_id,
    )
    temporal = initial_state(key, ORIGIN)
    for sequence in range(3):
        at = ORIGIN + timedelta(seconds=sequence)
        observation = SlotObservation(
            key, sequence, at, at, state, None, f"synthetic/{sequence}", None, True
        )
        temporal = observe_slot(temporal, observation, at, TemporalPolicy()).state
    return replace(temporal, trust_mode="demonstration") if demonstration else temporal


def test_two_partial_views_are_isolated_and_never_double_counted():
    data = fixture_map()
    authorities = {
        ("synthetic-parking", "slot-01"): "camera-west",
        ("synthetic-parking", "slot-02"): "camera-east",
    }
    registry = AvailabilityRegistry(data, authorities, clock_domain="controlled_replay")
    west = CameraStream("synthetic-parking", "camera-west", 1, "a" * 64, "west/0")
    east = replace(west, camera_id="camera-east", session_id="east/0")
    registry.begin_stream(west)
    registry.begin_stream(east)
    at = ORIGIN + timedelta(seconds=2)
    until = at + timedelta(seconds=4)
    registry.observe(
        west,
        [confirmed(west, "slot-01")],
        bundle_sequence=0,
        view_status="verified",
        view_valid_until=until,
        at=at,
    )
    registry.observe(
        east,
        [confirmed(east, "slot-01", "occupied"), confirmed(east, "slot-02")],
        bundle_sequence=0,
        view_status="verified",
        view_valid_until=until,
        at=at,
    )
    assert registry.snapshot(at)["confirmed_free"] == 2
    registry.invalidate("synthetic-parking", "camera-west")
    assert registry.snapshot(at)["confirmed_free"] == 1
    restarted = replace(west, session_id="west/1")
    registry.begin_stream(restarted)
    with pytest.raises(ValueError, match="Inactive"):
        registry.observe(
            west,
            [confirmed(west, "slot-01")],
            bundle_sequence=0,
            view_status="verified",
            view_valid_until=until,
            at=at + timedelta(seconds=1),
        )
    assert registry.snapshot(until)["confirmed_free"] == 0
    with pytest.raises(ValueError, match="backwards"):
        registry.snapshot(at)


@pytest.mark.parametrize("mode", ["held", "demonstration", "unverifiable", "expired"])
def test_aggregation_cannot_promote_trust_or_extend_view_validity(mode):
    registry = AvailabilityRegistry(
        fixture_map(),
        {("synthetic-parking", "slot-01"): "camera-west"},
        clock_domain="controlled_replay",
    )
    stream = CameraStream("synthetic-parking", "camera-west", 1, "a" * 64, "west/0")
    registry.begin_stream(stream)
    at = ORIGIN + timedelta(seconds=2)
    state = confirmed(stream, "slot-01", demonstration=mode == "demonstration")
    if mode == "held":
        state = replace(state, status="held")
    registry.observe(
        stream,
        [state],
        bundle_sequence=0,
        view_status="unverifiable" if mode == "unverifiable" else "verified",
        view_valid_until=at if mode == "expired" else at + timedelta(seconds=4),
        at=at,
    )
    assert registry.snapshot(at)["confirmed_free"] == 0


def test_bad_bundle_is_atomic_and_wrong_geometry_cannot_start():
    registry = AvailabilityRegistry(
        fixture_map(), {("synthetic-parking", "slot-01"): "camera-west"}
    )
    stream = CameraStream("synthetic-parking", "camera-west", 1, "a" * 64, "west/0")
    with pytest.raises(ValueError, match="geometry"):
        registry.begin_stream(replace(stream, configuration_revision=2))
    registry.begin_stream(stream)
    at = ORIGIN + timedelta(seconds=2)
    state = confirmed(stream, "slot-01")
    registry.observe(
        stream,
        [state],
        bundle_sequence=0,
        view_status="verified",
        view_valid_until=at + timedelta(seconds=4),
        at=at,
    )
    with pytest.raises(ValueError):
        registry.observe(
            stream,
            [confirmed(stream, "foreign")],
            bundle_sequence=1,
            view_status="verified",
            view_valid_until=at + timedelta(seconds=4),
            at=at + timedelta(seconds=1),
        )
    assert registry.snapshot(at)["confirmed_free"] == 1


def test_independent_parkings_can_reuse_camera_and_slot_ids():
    data = fixture_map()
    other = copy.deepcopy(data)
    other["parkings"][0]["id"] = "other-parking"
    for frame in other["frames"]:
        frame["id"] = "other-" + frame["id"]
    for area in other["areas"]:
        area.update(
            id="other-" + area["id"],
            frame_id="other-" + area["frame_id"],
            parking_id="other-parking",
        )
    for feature in other["features"]:
        feature.update(
            id="other-" + feature["id"], area_id="other-" + feature["area_id"]
        )
    for slot in other["slots"]:
        slot["parking_id"] = "other-parking"
    for camera in other["cameras"]:
        camera.update(
            parking_id="other-parking",
            area_ids=["other-" + a for a in camera["area_ids"]],
        )
    for name in ("parkings", "frames", "areas", "features", "slots", "cameras"):
        data[name] += other[name]
    registry = AvailabilityRegistry(
        data,
        {(p, "slot-01"): "camera-west" for p in ("synthetic-parking", "other-parking")},
    )
    first = CameraStream("synthetic-parking", "camera-west", 1, "a" * 64, "first/0")
    second = replace(first, parking_id="other-parking", session_id="second/0")
    at = ORIGIN + timedelta(seconds=2)
    for stream in (first, second):
        registry.begin_stream(stream)
        registry.observe(
            stream,
            [confirmed(stream, "slot-01")],
            bundle_sequence=0,
            view_status="verified",
            view_valid_until=at + timedelta(seconds=3),
            at=at,
        )
    assert registry.snapshot(at)["confirmed_free"] == 2
    registry.invalidate(first.parking_id, first.camera_id)
    assert registry.snapshot(at)["confirmed_free"] == 1


def test_shared_model_pool_loads_once_and_serializes_inference(tmp_path):
    assets = tmp_path / "assets.json"
    assets.write_text("synthetic assets")
    calls = []
    lock = Lock()
    concurrent = 0

    class Model:
        def predict_frame(self, frame, projections, *, timings):
            nonlocal concurrent
            with lock:
                concurrent += 1
                assert concurrent == 1
            sleep(0.005)
            with lock:
                concurrent -= 1
            return frame

    def loader(path, *, device, model):
        calls.append((path, device, model))
        return Model()

    pool = ModelPool(loader)
    first = pool.get(assets, backend="test", device="cpu")
    assert first is pool.get(assets, backend="test", device="cpu")
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(
            workers.map(lambda i: first.predict_frame(i, (), timings=None), range(6))
        )
    assert results == list(range(6)) and len(calls) == 1


def test_gpu_execution_is_bounded_across_different_models_and_weight_pools(tmp_path):
    assets = tmp_path / "assets.json"
    assets.write_text("{}")
    guard = Lock()
    active = maximum = 0

    class GPU:
        device = "cuda:0"

        def predict_frame(self, *args, **kwargs):
            nonlocal active, maximum
            with guard:
                active += 1
                maximum = max(maximum, active)
            sleep(0.02)
            with guard:
                active -= 1

        def predict(self, *args, **kwargs):
            return self.predict_frame(*args, **kwargs)

    pool = ModelPool(loader=lambda *a, **k: GPU())
    other = pool.fork()
    first = pool.get(assets, backend="acpds-rcnn", device="cuda")
    second = other.get(assets, backend="convnext-roi4", device="cuda")
    with ThreadPoolExecutor(max_workers=2) as worker:
        futures = [
            worker.submit(first.predict_frame, None, ()),
            worker.submit(second.predict, None, ()),
        ]
        for future in futures:
            future.result()
    assert maximum == 1
    assert first._models is not second._models
