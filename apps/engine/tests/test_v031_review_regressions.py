"""Independent installed-wheel regressions; no source mutations."""

import copy
from dataclasses import replace
from datetime import timedelta
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from time import sleep, perf_counter
import numpy as np
import pytest


from test_multicamera_runtime import fixture, Models, ORIGIN, Source
from parkvision.occupancy.runtime import SourceClock
from parkvision.occupancy.inference import InferenceResult, VehicleDetection
from parkvision.spatial.model import combine_maps


def test_rtsp_demonstration_has_a_valid_tracking_clock():
    class Occupied(Models):
        def predict_frame(self, frame, projections, *, timings=None):
            return InferenceResult(
                {p.parking_slot_id: 0.99 for p in projections},
                (VehicleDetection((450.0, 220.0, 590.0, 420.0), 0.99, "car"),),
            )

    runtime, output = fixture(loader=lambda *a, **k: Occupied())

    class HostReceiptSource(Source):
        def __iter__(self):
            for event in super().__iter__():
                if event.frame is not None:
                    event = replace(
                        event,
                        frame=replace(
                            event.frame,
                            captured_at=runtime.clock() - timedelta(seconds=1),
                        ),
                    )
                yield replace(event, pts_seconds=None)

    runtime.specs = [
        replace(
            s,
            source=HostReceiptSource(
                s.setup.camera_id,
                frames=8,
                delay=0.05,
                size=s.setup.configuration.camera_image_sizes[s.setup.camera_id],
            ),
            mapping=SourceClock(ORIGIN, kind="host_utc"),
        )
        for s in runtime.specs
    ]
    # Accelerated controlled host receipt clock; the 1s gap avoids racing
    # the loop timestamp while retaining all freshness and temporal gates.
    start = perf_counter()
    from parkvision.occupancy.runtime import MultiCameraRuntime

    runtime = MultiCameraRuntime(
        runtime.spatial_map,
        runtime.registry.authorities,
        runtime.specs,
        output,
        mode="rtsp",
        model_pool=runtime.pool,
        clock=lambda: ORIGIN + timedelta(seconds=(perf_counter() - start) * 20),
    )
    result = runtime.run()
    errors = [e for e in output.events if e["event"] == "camera_error"]

    assert errors == [], [(e["error"], e["detail"]) for e in errors]
    assert all(c["counts"]["successful_inferences"] == 8 for c in result["cameras"])


def test_reused_camera_ids_keep_total_throughput_for_both_parkings():
    runtime, output = fixture()
    first, second = runtime.specs
    # Reuse an existing canonical camera/projection ID in another parking.
    cfg = first.setup.configuration
    cfg = replace(
        cfg,
        parking=replace(cfg.parking, id="second-parking"),
        cameras=tuple(replace(c, parking_id="second-parking") for c in cfg.cameras),
        slots=tuple(replace(s, parking_id="second-parking") for s in cfg.slots),
    )
    setup = replace(first.setup, configuration=cfg)
    second = replace(
        first,
        setup=setup,
        source=Source(
            first.setup.camera_id,
            frames=5,
            size=setup.configuration.camera_image_sizes[setup.camera_id],
        ),
    )
    from parkvision.spatial.model import map_from_camera

    maps = []
    for i, s in enumerate([first, second]):
        maps.append(
            map_from_camera(
                s.setup.configuration,
                s.setup.camera_id,
                s.setup.configuration_sha256,
                map_id="map",
                area_id=f"area-{i}",
                frame=dict(
                    id=f"frame-{i}",
                    kind="image",
                    units="pixel",
                    axes="x_right_y_down",
                    reference="test",
                ),
            )
        )
    merged = combine_maps(maps, map_id="merged")
    from parkvision.occupancy.runtime import MultiCameraRuntime

    rt = MultiCameraRuntime(
        merged,
        {
            (
                s.setup.configuration.parking.id,
                s.setup.projections[0].parking_slot_id,
            ): s.setup.camera_id
            for s in [first, second]
        },
        [first, second],
        output,
        model_pool=runtime.pool,
    )
    result = rt.run()
    completed = sum(c["counts"]["completed"] for c in result["cameras"])
    processing = (
        result["elapsed_seconds"]
        - result["model_load_seconds"]
        - result["registration_acceleration"]["warmup_seconds"]
    )
    assert completed == 10
    rates = result["throughput_samples_per_second"]
    assert len(rates) == 2 and all(
        "camera-east" in cameras for cameras in rates.values()
    )
    assert len({c["session_id"] for c in result["cameras"]}) == 2
    assert result["throughput_total_samples_per_second"] == pytest.approx(
        completed / processing
    )


def test_exception_during_one_worker_never_promotes_or_stops_other_camera():
    class Failing(Models):
        def predict_frame(self, frame, *a, **k):
            if frame.camera_id == "camera-east" and frame.sequence == 3:
                raise RuntimeError("independent-injected-failure")
            return super().predict_frame(frame, *a, **k)

    runtime, output = fixture(loader=lambda *a, **k: Failing())
    result = runtime.run()
    assert result["cameras"][1]["counts"]["completed"] == 5
    assert result["cameras"][0]["counts"]["failed"] == 1
    assert all(e["snapshot"]["confirmed_free"] == 0 for e in output.events)
    assert all(r["estimate"] is None for r in result["slots"])


def test_buffer_is_bounded_and_stop_rejects_late_native_result():
    entered, release = Event(), Event()

    class Blocking(Models):
        def predict_frame(self, *a, **k):
            entered.set()
            assert release.wait(5)
            return super().predict_frame(*a, **k)

    runtime, output = fixture(loader=lambda *a, **k: Blocking())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(runtime.run)
        assert entered.wait(3)
        sleep(0.1)
        assert all(p.decoded <= 3 for p in runtime.pumps)
        assert all(c.counts["dispatched"] <= 1 for c in runtime.cameras)
        runtime.stop()
        for _ in range(100):
            if any(e.get("reason") == "stopped" for e in output.events):
                break
            sleep(0.01)
        assert any(e.get("reason") == "stopped" for e in output.events)
        release.set()
        result = future.result(5)
    assert all(c["inflight_jobs"] == c["queued_frames"] == 0 for c in result["cameras"])
    assert all(r["estimate"] is None for r in result["slots"])


def test_manifest_pin_is_checked_after_start_before_each_work(tmp_path):
    assets = tmp_path / "assets.json"
    assets.write_text("{}")
    runtime, output = fixture()
    runtime.specs = [
        replace(s, assets=assets, assets_sha256=None) for s in runtime.specs
    ]
    original = runtime._publish

    def publish(kind, *a, **k):
        out = original(kind, *a, **k)
        if kind == "runtime_started":
            assets.write_text('{"changed":true}')
        return out

    runtime._publish = publish
    result = runtime.run()
    assert all(c["counts"]["successful_inferences"] == 0 for c in result["cameras"])
    assert all(e["snapshot"]["confirmed_free"] == 0 for e in output.events)


def test_transient_observation_writer_error_withdraws_before_next_observation():
    runtime, output = fixture()
    seen = []

    class Transient:
        def publish(self, event, snapshot):
            if (
                event["event"] == "observation"
                and event["source_sequence"] == 2
                and event["camera"][1] == "camera-east"
            ):
                raise OSError("independent-transient-write-failure")
            seen.append(copy.deepcopy(event))

    runtime.output = Transient()
    result = runtime.run()
    errors = [e for e in seen if e.get("reason") == "processing_error"]
    assert errors and all(
        r["estimate"] is None
        for r in errors[0]["snapshot"]["slots"]
        if r["authority_camera_id"] == "camera-east"
    )
    assert result["cameras"][1]["counts"]["successful_inferences"] == 5


def test_batch_and_scalar_svd_rank_agree_for_weak_second_direction():
    from parkvision.detection.frame_registration import (
        _fit_subpixel_patch,
        _batch_subpixel,
    )

    rng = np.random.default_rng(42)
    x = rng.uniform(0, 255, (1, 100)).astype(np.float32)
    image = np.repeat(x, 100, axis=0) + rng.normal(0, 0.0001, (100, 100)).astype(
        np.float32
    )
    point = np.float64([50.0, 50.0])
    scalar = _fit_subpixel_patch(image, image, point, point, 21)
    batch = _batch_subpixel(image, image, point[None], point[None], 21)[0]
    assert scalar is None
    assert not np.isfinite(batch).any()


def test_result_at_exact_five_second_deadline_is_expired():
    entered, release = Event(), Event()

    class Blocking(Models):
        def predict_frame(self, *a, **k):
            entered.set()
            assert release.wait(5)
            return super().predict_frame(*a, **k)

    runtime, output = fixture(loader=lambda *a, **k: Blocking())
    from parkvision.occupancy.runtime import MultiCameraRuntime

    spec = replace(runtime.specs[0], source=Source("camera-east", frames=1))
    now = [ORIGIN]
    rt = MultiCameraRuntime(
        runtime.spatial_map,
        runtime.registry.authorities,
        [spec],
        output,
        mode="paced",
        model_pool=runtime.pool,
        clock=lambda: now[0],
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(rt.run)
        assert entered.wait(3)
        now[0] = ORIGIN + timedelta(seconds=5)
        release.set()
        result = future.result(5)
    assert result["cameras"][0]["counts"]["expired"] == 1
    assert not any(e["event"] == "observation" for e in output.events)
    assert all(r["estimate"] is None for r in result["slots"])


def test_nonmonotonic_source_sequence_is_withdrawn_before_result():
    runtime, output = fixture()

    class Regressing(Source):
        def __iter__(self):
            for event in super().__iter__():
                if event.frame is not None and event.frame.sequence == 3:
                    event = replace(event, frame=replace(event.frame, sequence=2))
                yield event

    runtime.specs = [
        (
            replace(
                s,
                source=Regressing(
                    s.setup.camera_id,
                    size=s.setup.configuration.camera_image_sizes[s.setup.camera_id],
                ),
            )
            if i == 0
            else s
        )
        for i, s in enumerate(runtime.specs)
    ]
    result = runtime.run()
    assert any(e.get("reason") == "invalid_frame" for e in output.events)
    assert result["cameras"][0]["counts"]["discarded"] == 1
    assert result["cameras"][1]["counts"]["completed"] == 5


@pytest.mark.parametrize("camera_id", ["c" * 121, "camera//east"])
def test_qualified_runtime_accepts_canonical_camera_identifiers(camera_id):
    from parkvision.capture.camera_integrity import IntegrityResult
    from parkvision.occupancy.live import CHECKPOINTS
    from parkvision.occupancy.runtime import MultiCameraRuntime
    from parkvision.spatial.model import map_from_camera

    class Reference:
        def check(self, image):
            return IntegrityResult("verified", "synthetic-only", "a" * 64, "b" * 64)

    models = Models()
    models.provenance = {"per_slot": {"sha256": CHECKPOINTS["acpds-rcnn"]}}
    runtime, output = fixture(loader=lambda *a, **k: models)
    s = runtime.specs[0]
    cfg = s.setup.configuration
    old = s.setup.camera_id
    cfg = replace(
        cfg,
        cameras=tuple(
            replace(c, id=camera_id) if c.id == old else c for c in cfg.cameras
        ),
        projections=tuple(
            replace(p, camera_id=camera_id) if p.camera_id == old else p
            for p in cfg.projections
        ),
        camera_image_sizes={
            camera_id if k == old else k: v for k, v in cfg.camera_image_sizes.items()
        },
    )
    setup = replace(
        s.setup,
        configuration=cfg,
        camera_id=camera_id,
        projections=tuple(replace(p, camera_id=camera_id) for p in s.setup.projections),
    )
    spec = replace(
        s,
        setup=setup,
        trust_mode="qualified",
        integrity_reference=Reference(),
        source=Source(camera_id),
    )
    data = map_from_camera(
        cfg,
        camera_id,
        s.setup.configuration_sha256,
        map_id="valid-camera-id",
        area_id="area",
        frame=dict(
            id="pixels",
            kind="image",
            units="pixel",
            axes="x_right_y_down",
            reference="synthetic",
        ),
    )
    rt = MultiCameraRuntime(
        data,
        {(cfg.parking.id, setup.projections[0].parking_slot_id): camera_id},
        [spec],
        output,
        model_pool=runtime.pool,
    )
    result = rt.run()
    assert result["cameras"][0]["counts"]["successful_inferences"] == 5


def test_rtsp_receipt_after_loop_timestamp_is_not_a_future_frame(monkeypatch):
    import parkvision.occupancy.runtime as module

    runtime, output = fixture()
    now = [ORIGIN]

    class ReceiptSource(Source):
        def __iter__(self):
            for event in super().__iter__():
                if event.frame is not None:
                    captured = ORIGIN + timedelta(
                        seconds=event.frame.sequence
                        + 0.5 * (self.camera == "camera-west")
                    )
                    event = replace(
                        event, frame=replace(event.frame, captured_at=captured)
                    )
                yield replace(event, pts_seconds=None)

    specs = [
        replace(
            s,
            source=ReceiptSource(
                s.setup.camera_id,
                size=s.setup.configuration.camera_image_sizes[s.setup.camera_id],
            ),
            mapping=SourceClock(ORIGIN, kind="host_utc"),
        )
        for s in runtime.specs
    ]
    status = module._Pump.status

    def receive(pump):
        value = status(pump)
        if value[4] is not None:
            now[0] = max(now[0], value[4][1].frame.captured_at)
        return value

    monkeypatch.setattr(module._Pump, "status", receive)
    rt = module.MultiCameraRuntime(
        runtime.spatial_map,
        runtime.registry.authorities,
        specs,
        output,
        mode="rtsp",
        model_pool=runtime.pool,
        clock=lambda: now[0],
    )
    result = rt.run()
    assert all(c["counts"]["successful_inferences"] == 5 for c in result["cameras"]), (
        result["cameras"],
        [(e["event"], e.get("reason")) for e in output.events],
    )
    assert not any(e.get("reason") == "future_frame" for e in output.events)
