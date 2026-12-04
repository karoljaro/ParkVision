import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from time import sleep

import numpy as np
import pytest

from parkvision.capture.frame import Frame
from parkvision.capture.occupancy_source import FrameEvent
from parkvision.configuration import load_configuration
from parkvision.occupancy.inference import InferenceResult
from parkvision.occupancy.multicamera import ModelPool
from parkvision.occupancy.observe import ObservationSetup
from parkvision.occupancy.runtime import CameraSpec, MultiCameraRuntime, SourceClock
from parkvision.spatial.model import map_from_camera, validate_map

ORIGIN = datetime(2000, 1, 1, tzinfo=timezone.utc)


class Source:
    def __init__(
        self,
        camera,
        frames=5,
        *,
        fail=False,
        delay=0,
        disconnect_at=None,
        size=(1280, 720),
    ):
        self.camera, self.frames, self.fail = camera, frames, fail
        self.delay, self.disconnect_at = delay, disconnect_at
        self.size = size
        self.closed = False

    def __iter__(self):
        for i in range(self.frames):
            if self.closed:
                return
            if self.delay:
                sleep(self.delay)
            if i == self.disconnect_at:
                yield FrameEvent("disconnected", reason="test-loss")
            if self.fail:
                raise OSError("decoder failed")
            yield FrameEvent(
                "frame",
                Frame(
                    self.camera,
                    i,
                    ORIGIN + timedelta(seconds=i),
                    np.zeros((*self.size[::-1], 3), np.uint8),
                ),
                pts_seconds=float(i),
            )
        yield FrameEvent("eof")

    def close(self):
        self.closed = True


class Output:
    def __init__(self):
        self.events = []

    def publish(self, event, snapshot):
        self.events.append(copy.deepcopy(event))


class Models:
    def predict_frame(self, frame, projections, *, timings=None):
        sleep(0.005)
        return InferenceResult({p.parking_slot_id: 0.01 for p in projections}, ())


def fixture(*, fail=False, disconnect_at=None, loader=None):
    cfg = load_configuration(
        Path(__file__).parents[1] / "examples/parking-setup-v1.json"
    )
    data = None
    specs, authorities = [], {}
    for i, camera in enumerate(("camera-east", "camera-west")):
        width, height = cfg.camera_image_sizes[camera]
        projections = cfg.projections_for_camera(
            camera, image_width=width, image_height=height
        )
        # Disjoint physical coverage; the configuration still has both slots.
        projections = tuple(
            p
            for p in projections
            if p.parking_slot_id == ("slot-02" if i == 0 else "slot-01")
        )
        setup = ObservationSetup(cfg, "a" * 64, camera, projections)
        one = map_from_camera(
            cfg,
            camera,
            "a" * 64,
            map_id="runtime",
            area_id=camera,
            frame=dict(
                id=camera,
                kind="image",
                units="pixel",
                axes="x_right_y_down",
                reference="test",
            ),
        )
        if data is None:
            data = one
        else:
            data["cameras"] += one["cameras"]
            data["frames"] += one["frames"]
            data["areas"] += one["areas"]
        specs.append(
            CameraSpec(
                setup,
                Source(
                    camera,
                    size=(width, height),
                    fail=fail and i == 0,
                    delay=0.02 if i == 1 else 0,
                    disconnect_at=disconnect_at if i == 0 else None,
                ),
                Path(__file__),
                "acpds-rcnn",
                "cpu",
                SourceClock(ORIGIN, offset_seconds=i * 0.25),
                trust_mode="demonstration",
            )
        )
        authorities[(cfg.parking.id, projections[0].parking_slot_id)] = camera
    validate_map(data)
    loads = []

    def load(*args, **kwargs):
        loads.append(1)
        return Models()

    pool = ModelPool(loader=loader or load)
    output = Output()
    return MultiCameraRuntime(data, authorities, specs, output, model_pool=pool), output


def test_two_sources_have_explicit_clocks_partial_coverage_and_no_promotion():
    runtime, output = fixture()
    result = runtime.run()
    observations = [e for e in output.events if e["event"] == "observation"]
    assert len(observations) == 10
    assert {tuple(e["camera"]) for e in observations} == {
        c.key for c in runtime.cameras
    }
    assert all(e["snapshot"]["confirmed_free"] == 0 for e in observations)
    assert any(
        r["estimate"] and r["estimate"]["state"] == "free"
        for e in observations
        for r in e["snapshot"]["slots"]
    )
    assert all(c["counts"]["completed"] == 5 for c in result["cameras"])
    assert all(
        r["state"] == "unknown" and r["estimate"] is None for r in result["slots"]
    )
    for key in {tuple(e["camera"]) for e in observations}:
        seq = [e["bundle_sequence"] for e in observations if tuple(e["camera"]) == key]
        assert seq == sorted(seq) and len(seq) == len(set(seq))
    assert all(p.source.closed for p in runtime.pumps)
    assert len(runtime.pool._models) == 1


def test_decoder_failure_does_not_stop_other_source():
    runtime, output = fixture(fail=True)
    result = runtime.run()
    assert result["cameras"][1]["counts"]["completed"] == 5
    assert result["cameras"][0]["counts"]["completed"] == 0
    assert result["cameras"][0]["health"] == "source_error"
    assert not any(e["event"] == "camera_restarted" for e in output.events)


def test_restart_discards_inflight_result_and_does_not_reuse_evidence():
    runtime, output = fixture(disconnect_at=2)
    result = runtime.run()
    restarted = [e for e in output.events if e["event"] == "camera_restarted"]
    assert restarted
    assert result["cameras"][1]["counts"]["completed"] == 5
    assert runtime.cameras[0].epoch == 1
    assert all(e["snapshot"]["confirmed_free"] == 0 for e in output.events)


def test_source_clock_rejects_missing_pts_and_preserves_independent_origin():
    event = FrameEvent(
        "frame",
        Frame("camera", 0, ORIGIN, np.zeros((1, 1, 3), np.uint8)),
        pts_seconds=100,
    )
    assert SourceClock(ORIGIN, 99, 2).map(event) == ORIGIN + timedelta(seconds=3)
    with pytest.raises(ValueError):
        SourceClock(ORIGIN).map(FrameEvent("frame", event.frame))


def test_qualified_sources_keep_the_same_registry_gates_with_partial_coverage():
    from dataclasses import replace
    from parkvision.capture.camera_integrity import IntegrityResult
    from parkvision.occupancy.live import CHECKPOINTS

    class Reference:
        def check(self, image):
            return IntegrityResult("verified", "synthetic-only", "a" * 64, "b" * 64)

    models = Models()
    models.provenance = {"per_slot": {"sha256": CHECKPOINTS["acpds-rcnn"]}}
    runtime, output = fixture(loader=lambda *a, **k: models)
    runtime.specs = [
        replace(s, trust_mode="qualified", integrity_reference=Reference())
        for s in runtime.specs
    ]
    result = runtime.run()
    assert any(e["snapshot"]["confirmed_free"] == 2 for e in output.events)
    assert result["confirmed_free"] == 0
    assert all(c["counts"]["failed"] == 0 for c in result["cameras"])


def test_stop_withdraws_before_waiting_for_active_native_inference():
    from concurrent.futures import ThreadPoolExecutor

    entered, release = Event(), Event()

    class Blocking(Models):
        def predict_frame(self, *args, **kwargs):
            entered.set()
            assert release.wait(5)
            return super().predict_frame(*args, **kwargs)

    runtime, output = fixture(loader=lambda *a, **k: Blocking())
    with ThreadPoolExecutor(max_workers=1) as worker:
        future = worker.submit(runtime.run)
        assert entered.wait(3)
        runtime.stop()
        for _ in range(100):
            if any(e["event"] == "camera_withdrawn" for e in output.events):
                break
            sleep(0.01)
        assert any(e["event"] == "camera_withdrawn" for e in output.events)
        assert not future.done()
        release.set()
        result = future.result(timeout=5)
    assert result["confirmed_free"] == 0
    assert all(row["estimate"] is None for row in result["slots"])
    assert all(
        c["queued_frames"] == 0 and c["inflight_jobs"] == 0 for c in result["cameras"]
    )


def test_source_generation_is_withdrawn_while_inference_is_still_running():
    from concurrent.futures import ThreadPoolExecutor

    entered, release, healthy = Event(), Event(), Event()
    healthy.set()

    class Blocking(Models):
        def predict_frame(self, frame, *args, **kwargs):
            if frame.camera_id == "camera-east" and frame.sequence == 3:
                entered.set()
                assert release.wait(5)
            return super().predict_frame(frame, *args, **kwargs)

    runtime, output = fixture(loader=lambda *a, **k: Blocking())
    runtime.specs[0].source.is_current = lambda event: healthy.is_set()
    with ThreadPoolExecutor(max_workers=1) as worker:
        future = worker.submit(runtime.run)
        assert entered.wait(3)
        healthy.clear()
        for _ in range(100):
            if any(
                e.get("reason") == "source_generation_changed" for e in output.events
            ):
                break
            sleep(0.01)
        assert any(
            e.get("reason") == "source_generation_changed" for e in output.events
        )
        assert not future.done()
        release.set()
        result = future.result(timeout=5)
    assert result["cameras"][0]["counts"]["discarded"] >= 1
    assert result["cameras"][1]["counts"]["completed"] == 5


def test_writer_failure_releases_sources_and_invalidates_every_camera():
    runtime, output = fixture()

    class BrokenOutput:
        def publish(self, event, snapshot):
            raise OSError("disk write failed")

    runtime.output = BrokenOutput()
    with pytest.raises((OSError, ExceptionGroup)):
        runtime.run()
    assert all(p.source.closed and not p.thread.is_alive() for p in runtime.pumps)
    assert all(
        row["state"] == "unknown" for row in runtime.registry.snapshot(ORIGIN)["slots"]
    )
    assert all(c.future is None for c in runtime.cameras)


def test_changed_asset_manifest_does_not_load_new_weights_in_an_existing_session(
    tmp_path,
):
    from dataclasses import replace

    assets = tmp_path / "assets.json"
    assets.write_text("{}")
    loaded = []
    runtime, output = fixture(loader=lambda *a, **k: loaded.append(1) or Models())
    runtime.specs = [
        replace(s, assets=assets, assets_sha256=None) for s in runtime.specs
    ]
    assets.write_text('{"changed":true}')
    result = runtime.run()
    assert loaded == []
    assert all(c["health"] == "model_load_failed" for c in result["cameras"])
    assert result["confirmed_free"] == 0 and result["loading_errors"]
