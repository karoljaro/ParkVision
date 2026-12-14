"""Bounded sources with the existing temporal and availability domains."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from hashlib import sha256
from math import isfinite
from threading import Condition, Event, Thread
from time import perf_counter
from uuid import uuid4
from collections import deque

import numpy as np

from . import operator_frame
from .demo_session import DemonstrationSession
from .inference import predict_frame
from .assets import file_hash
from pathlib import Path
from .live import CHECKPOINTS, LiveSession, ViewMonitor, utc_now
from .multicamera import AvailabilityRegistry, CameraStream, ModelPool
from .observe import ObservationRequest, evaluate_frame
from ..domain.temporal_occupancy import estimate_valid_until
from ..detection.registration_acceleration import warm_registration_acceleration


@dataclass(frozen=True, slots=True)
class SourceClock:
    """Explicit replay mapping; PTS of different files are never compared directly."""

    coordinator_origin: datetime
    source_origin_pts: float = 0.0
    offset_seconds: float = 0.0
    kind: str = "pts"

    def __post_init__(self):
        if (
            not isinstance(self.coordinator_origin, datetime)
            or self.coordinator_origin.utcoffset() is None
            or self.kind
            not in {
                "pts",
                "host_utc",
            }
        ):
            raise ValueError("An aware origin and explicit source clock are required")
        if not all(
            type(x) in (int, float) and isfinite(x)
            for x in (self.source_origin_pts, self.offset_seconds)
        ):
            raise ValueError("Clock offsets must be finite")

    def map(self, event):
        if self.kind == "host_utc":
            at = event.frame.captured_at
            if at.utcoffset() is None:
                raise ValueError("Source receipt requires an aware clock")
            return at
        pts = event.pts_seconds
        if pts is None or not isfinite(pts) or pts < self.source_origin_pts:
            raise ValueError("Invalid source PTS")
        return self.coordinator_origin + timedelta(
            seconds=pts - self.source_origin_pts + self.offset_seconds
        )


@dataclass(frozen=True)
class CameraSpec:
    setup: object
    source: object
    assets: object
    backend: str
    device: str
    mapping: SourceClock
    trust_mode: str = "qualified"
    integrity_reference: object = None
    diagnostic_slot_ids: tuple = ()
    source_id: str = "configured-source"
    profile: bool = False
    precision: str = "fp32"
    assets_sha256: str | None = None

    def __post_init__(self):
        assets = Path(self.assets)
        observed = file_hash(assets)
        if self.assets_sha256 is not None and observed != self.assets_sha256:
            raise ValueError("Model manifest differs from the pinned input")
        object.__setattr__(self, "assets", assets)
        object.__setattr__(self, "assets_sha256", observed)
        if self.precision not in {"fp32", "fp16"}:
            raise ValueError("Unsupported inference precision")
        if self.trust_mode not in {"qualified", "demonstration"}:
            raise ValueError("Explicit camera trust mode required")
        if self.trust_mode == "qualified" and not self.setup.configuration.is_approved:
            raise ValueError("Qualified source requires approved geometry")
        if not self.setup.projections:
            raise ValueError("Camera requires at least one projection")
        width, height = self.setup.configuration.camera_image_sizes[
            self.setup.camera_id
        ]
        canonical = {
            p.parking_slot_id: p
            for p in self.setup.configuration.projections_for_camera(
                self.setup.camera_id, image_width=width, image_height=height
            )
        }
        selected = tuple(self.setup.projections)
        if len({p.parking_slot_id for p in selected}) != len(selected) or any(
            canonical.get(p.parking_slot_id) != p for p in selected
        ):
            raise ValueError(
                "Camera coverage must use the saved configuration geometry"
            )
        if not set(self.diagnostic_slot_ids) <= {
            p.parking_slot_id for p in self.setup.projections
        }:
            raise ValueError("Diagnostic IDs must belong to this camera")


class _Pump:
    """One decoded frame of lookahead, no unbounded executor or image queue."""

    def __init__(self, source, *, stop):
        self.source, self.stop = source, stop
        self.condition = Condition()
        self.pending = None
        self.epoch = 0
        self.health, self.reason = "starting", None
        self.ended = False
        self.decoded = self.dropped = self.skipped = 0
        self.thread = Thread(target=self._run, daemon=True)

    def _run(self):
        try:
            for event in self.source:
                if self.stop.is_set():
                    break
                with self.condition:
                    self.skipped += event.skipped_frames
                    if event.kind == "disconnected":
                        self.epoch += 1
                        self.dropped += self.pending is not None
                        self.pending = None
                        self.health, self.reason = "disconnected", event.reason
                        self.condition.notify_all()
                    elif event.kind == "frame":
                        self.decoded += 1
                        while self.pending is not None and not self.stop.is_set():
                            self.condition.wait(0.1)
                        if self.stop.is_set():
                            break
                        self.pending = (self.epoch, event)
                        self.health = "streaming"
                        self.condition.notify_all()
                    elif event.kind == "eof":
                        break
                    elif event.kind != "heartbeat":
                        raise ValueError("Invalid source event")
        except Exception as error:
            with self.condition:
                self.epoch += 1
                self.dropped += self.pending is not None
                self.pending = None
                self.health, self.reason = "error", type(error).__name__
        finally:
            with self.condition:
                self.ended = True
                self.condition.notify_all()

    def status(self):
        with self.condition:
            return self.epoch, self.health, self.reason, self.ended, self.pending

    def take(self):
        with self.condition:
            value, self.pending = self.pending, None
            self.condition.notify_all()
            return value

    def close(self):
        with self.condition:
            self.dropped += self.pending is not None
            self.pending = None
            self.condition.notify_all()
        self.source.close()
        self.thread.join()


class _Camera:
    def __init__(self, spec, run_id, at):
        self.spec, self.run_id = spec, run_id
        self.epoch = 0
        self.sequence = 0
        self.future = None
        self.job = None
        self.finished = False
        self.mapping = spec.mapping
        self.reanchor = False
        self.awaiting_recovery = False
        self.counts = dict(
            dispatched=0,
            completed=0,
            failed=0,
            expired=0,
            discarded=0,
            successful_inferences=0,
            inference_errors=0,
            gated=0,
        )
        self.latencies = deque(maxlen=4096)
        self.ages = deque(maxlen=4096)
        self.new_session(at)

    @property
    def key(self):
        return self.spec.setup.configuration.parking.id, self.spec.setup.camera_id

    def new_session(self, at):
        spec = self.spec
        # Domain identifiers are opaque, not session path segments. Length-prefix
        # the parking/camera pair before hashing to preserve its full identity.
        parking, camera = self.key
        identity = sha256(f"{len(parking)}:{parking}{camera}".encode()).hexdigest()
        session_id = f"multi/{self.run_id}/{identity}/{self.epoch}"
        if spec.trust_mode == "qualified":
            self.session = LiveSession(
                spec.setup,
                self.key[0],
                session_id,
                spec.backend,
                spec.diagnostic_slot_ids,
                requested_device=spec.device,
            )
        else:
            self.session = DemonstrationSession(
                spec.setup, session_id, diagnostic_slot_ids=spec.diagnostic_slot_ids
            )
        self.session.start(at)
        self.view = ViewMonitor(spec.integrity_reference, 5.0, 10.0)
        self.stream = CameraStream(
            *self.key,
            spec.setup.configuration.revision,
            spec.setup.configuration_sha256,
            self.session.session_id,
        )
        self.sequence = 0
        self.last_source_sequence = self.last_pts = None
        self.health = "starting"

    def allocate(self):
        value = self.sequence
        self.sequence += 1
        return value


def _work(
    spec,
    stream,
    view_verified,
    max_gap,
    event,
    captured,
    dispatched,
    do_check,
    pool,
    live,
    clock,
):
    if file_hash(spec.assets) != spec.assets_sha256:
        raise ValueError("Model manifest changed during the camera session")
    models = pool.get(spec.assets, backend=spec.backend, device=spec.device)
    frame = replace(event.frame, captured_at=captured)
    timings = {} if spec.profile else None
    result = spec.integrity_reference.check(frame.image) if do_check else None
    context = nullcontext()
    if spec.precision == "fp16":
        if not models.device.startswith("cuda:"):
            raise ValueError("Experimental FP16 requires CUDA; CPU uses FP32")
        import torch

        context = torch.autocast(device_type="cuda", dtype=torch.float16)
    with context:
        if spec.trust_mode == "demonstration":
            return (
                result,
                predict_frame(models, frame, spec.setup.projections, timings=timings),
                timings or {},
            )
        if ((models.provenance or {}).get("per_slot") or {}).get(
            "sha256"
        ) != CHECKPOINTS[spec.backend]:
            raise ValueError("Loaded model differs from pinned checkpoint")
        at = clock() if live else dispatched
        verified = result.status == "verified" if result else view_verified
        request = ObservationRequest(
            session_id=stream.session_id,
            sequence=frame.sequence,
            captured_at=captured,
            evaluated_at=at,
            max_age_seconds=max_gap,
            view_confirmed=verified,
            model=spec.backend,
            image_source=spec.source_id,
            image_sha256=sha256(frame.image).hexdigest(),
            evaluation_clock="host_utc" if live else "coordinator_replay",
        )
        return (
            result,
            evaluate_frame(
                spec.setup, request, frame.image, lambda: models, timings=timings
            ),
            timings or {},
        )


class MultiCameraRuntime:
    """Single owner of domain state; workers only return immutable frame results.

    Offline advances a virtual coordinator clock only after outstanding jobs
    finish. Paced replay and RTSP use host receipt/deadline time. A source fault
    withdraws its contribution before waiting for native inference to finish.
    """

    def __init__(
        self,
        spatial_map,
        authorities,
        cameras,
        output,
        *,
        mode="offline",
        model_pool=None,
        clock=utc_now,
        graph=None,
        route_start=None,
        demonstration_routing=False,
        share_models=True,
    ):
        if mode not in {"offline", "paced", "rtsp"} or not 1 <= len(cameras) <= 32:
            raise ValueError("Expected a supported mode and 1..32 sources")
        keys = [(s.setup.configuration.parking.id, s.setup.camera_id) for s in cameras]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate camera session")
        if mode == "rtsp" and any(s.mapping.kind != "host_utc" for s in cameras):
            raise ValueError("RTSP requires explicit host receipt clocks")
        from ..spatial.routing import validate_graph

        if graph is not None:
            validate_graph(graph, spatial_map)
            if route_start not in {n["id"] for n in graph["nodes"]}:
                raise ValueError("Routing requires a configured start node")
        self.spatial_map, self.graph, self.route_start = spatial_map, graph, route_start
        self.demonstration_routing = demonstration_routing
        self.specs, self.output, self.mode, self.clock = cameras, output, mode, clock
        self.registry = AvailabilityRegistry(
            spatial_map,
            authorities,
            clock_domain="controlled_replay" if mode == "offline" else "host_utc",
        )
        self.pool = model_pool or ModelPool()
        self.pools = (
            [self.pool] * len(cameras)
            if share_models
            else [self.pool.fork() for _ in cameras]
        )
        self.stop_requested = Event()
        self.run_id = uuid4().hex
        self.cameras = []
        self.pumps = []
        self._started = False
        self.event_index = 0

    def stop(self):
        self.stop_requested.set()

    def _publish(self, kind, at, camera=None, **fields):
        from ..publication import identify

        snapshot = self.registry.snapshot(at, include_estimates=True)
        if self.graph is not None:
            from ..spatial.routing import route_to_available

            snapshot["routing"] = route_to_available(
                self.graph,
                self.spatial_map,
                self.route_start,
                snapshot,
                at=at,
                allow_proposed=self.demonstration_routing,
                allow_demonstration=self.demonstration_routing,
            )
        snapshot.update(
            kind="parkvision_multi_camera",
            run_id=self.run_id,
            mode=self.mode,
            published_at=self.clock().isoformat(),
            cameras=[
                self._camera_document(c, p) for c, p in zip(self.cameras, self.pumps)
            ],
        )
        snapshot = identify(snapshot, self.event_index)
        self.output.publish(
            {
                "schema_version": 2,
                "event": kind,
                "event_index": str(self.event_index),
                "camera": list(camera.key) if camera else None,
                **fields,
                "snapshot": snapshot,
            },
            snapshot,
        )
        self.event_index += 1
        return snapshot

    @staticmethod
    def _camera_document(camera, pump):
        latencies = list(camera.latencies)
        return dict(
            parking_id=camera.key[0],
            camera_id=camera.key[1],
            session_id=camera.stream.session_id,
            health=camera.health,
            trust_mode=camera.spec.trust_mode,
            precision=camera.spec.precision,
            backend=camera.spec.backend,
            requested_device=camera.spec.device,
            assets_sha256=camera.spec.assets_sha256,
            counts={
                **camera.counts,
                "decoded": pump.decoded,
                "dropped": pump.dropped,
                "skipped": pump.skipped,
            },
            latency_seconds={
                f"p{p}": float(np.percentile(latencies, p)) if latencies else None
                for p in (50, 95, 99)
            },
            source_clock=dict(
                kind=camera.mapping.kind,
                source_origin_pts=camera.mapping.source_origin_pts,
                coordinator_origin=camera.mapping.coordinator_origin.isoformat(),
                offset_seconds=camera.mapping.offset_seconds,
            ),
            latency_basis="dispatch_to_result",
            latency_window_capacity=4096,
            latency_window_samples=len(latencies),
            coordinator_age_seconds={
                f"p{p}": float(np.percentile(camera.ages, p)) if camera.ages else None
                for p in (50, 95, 99)
            },
            frame_buffer_capacity=1,
            decoder_in_progress_capacity=1,
            queued_frames=int(pump.status()[4] is not None),
            inflight_jobs=int(camera.future is not None),
            maximum_inflight_jobs=1,
        )

    def _withdraw(self, camera, at, reason):
        sequence = camera.allocate()
        camera.session.advance(at, disconnected=True)
        camera.view.invalidate(reason)
        camera.view.check_in_progress = False
        self.registry.observe(
            camera.stream,
            (),
            bundle_sequence=sequence,
            view_status="unverifiable",
            view_valid_until=None,
            at=at,
        )
        camera.health = reason
        self._publish(
            "camera_withdrawn", at, camera, reason=reason, bundle_sequence=sequence
        )

    def run(self):
        if self._started:
            raise ValueError("Runtime is single-use")
        self._started = True
        live = self.mode != "offline"
        started = perf_counter()
        acceleration = warm_registration_acceleration()
        load_started = perf_counter()
        loading_errors = {}
        for index, spec in enumerate(self.specs):
            try:
                if file_hash(spec.assets) != spec.assets_sha256:
                    raise ValueError("Model manifest changed before runtime start")
                self.pools[index].get(
                    spec.assets, backend=spec.backend, device=spec.device
                )
            except Exception as error:
                loading_errors[index] = error
        model_load_seconds = perf_counter() - load_started
        at = (
            self.clock()
            if live
            else min(s.mapping.coordinator_origin for s in self.specs)
        )
        worker = ThreadPoolExecutor(max_workers=len(self.specs))
        try:
            for index, spec in enumerate(self.specs):
                camera = _Camera(spec, self.run_id, at)
                if self.mode == "paced":
                    camera.mapping = replace(spec.mapping, coordinator_origin=at)
                if index in loading_errors:
                    camera.finished = True
                    camera.health = "model_load_failed"
                    camera.counts["failed"] += 1
                self.registry.begin_stream(camera.stream)
                self.cameras.append(camera)
                pump = _Pump(spec.source, stop=self.stop_requested)
                self.pumps.append(pump)
                pump.thread.start()
            self._publish("runtime_started", at)
            while not self.stop_requested.is_set() and not all(
                c.finished for c in self.cameras
            ):
                if live:
                    at = self.clock()
                progressed = False
                for camera, pump in zip(self.cameras, self.pumps):
                    epoch, health, reason, ended, pending = pump.status()
                    # A receipt observed in this status may be newer than the
                    # outer loop timestamp (especially after another camera).
                    if live:
                        at = self.clock()
                    if camera.finished:
                        continue
                    if epoch != camera.epoch:
                        self._withdraw(camera, at, reason or "source_disconnected")
                        camera.epoch = epoch
                        camera.awaiting_recovery = True
                        progressed = True
                    if camera.future is not None:
                        source_current = getattr(camera.spec.source, "is_current", None)
                        sequence, stream, job_event, *_ = camera.job
                        if (
                            source_current is not None
                            and stream == camera.stream
                            and sequence == camera.sequence - 1
                            and not source_current(job_event)
                        ):
                            self._withdraw(camera, at, "source_generation_changed")
                    if camera.view.status == "verified" and not camera.view.verified(
                        at
                    ):
                        self._withdraw(camera, at, "view_verification_expired")
                    if camera.future is not None and camera.future.done():
                        self._complete(camera, at)
                        progressed = True
                    if camera.future is not None:
                        continue
                    if pending is None:
                        if ended:
                            self._withdraw(
                                camera,
                                at,
                                (
                                    "source_error"
                                    if health in {"error", "disconnected"}
                                    else "eof"
                                ),
                            )
                            camera.finished = True
                        continue
                    if camera.awaiting_recovery:
                        camera.new_session(at)
                        self.registry.begin_stream(camera.stream)
                        camera.reanchor = camera.mapping.kind == "pts"
                        camera.awaiting_recovery = False
                        self._publish("camera_restarted", at, camera)
                    try:
                        if camera.reanchor:
                            camera.mapping = replace(
                                camera.mapping,
                                coordinator_origin=at,
                                source_origin_pts=pending[1].pts_seconds,
                                offset_seconds=0.0,
                            )
                            camera.reanchor = False
                            self._publish("source_clock_reanchored", at, camera)
                        captured = camera.mapping.map(pending[1])
                    except ValueError, TypeError, AttributeError:
                        pump.take()
                        self._withdraw(camera, at, "invalid_source_clock")
                        camera.counts["discarded"] += 1
                        continue
                    if captured > at:
                        if camera.mapping.kind == "host_utc":
                            pump.take()
                            self._withdraw(camera, at, "future_frame")
                            camera.counts["discarded"] += 1
                        continue
                    selected = pump.take()
                    if selected is None or selected[0] != camera.epoch:
                        continue
                    epoch, event = selected
                    captured = camera.mapping.map(event)
                    frame = event.frame
                    if (
                        frame.camera_id != camera.key[1]
                        or type(frame.sequence) is not int
                        or frame.sequence < 0
                        or not isinstance(frame.image, np.ndarray)
                        or frame.image.dtype != np.uint8
                        or frame.image.ndim != 3
                        or frame.image.shape[2] != 3
                        or frame.image.shape[:2]
                        != tuple(
                            reversed(
                                camera.spec.setup.configuration.camera_image_sizes[
                                    camera.key[1]
                                ]
                            )
                        )
                        or (
                            camera.last_source_sequence is not None
                            and frame.sequence <= camera.last_source_sequence
                        )
                        or (
                            camera.last_pts is not None
                            and event.pts_seconds is not None
                            and event.pts_seconds <= camera.last_pts
                        )
                    ):
                        self._withdraw(camera, at, "invalid_frame")
                        camera.counts["discarded"] += 1
                        continue
                    camera.last_source_sequence, camera.last_pts = (
                        frame.sequence,
                        event.pts_seconds,
                    )
                    if (
                        at - captured
                    ).total_seconds() >= camera.session.policy.max_gap_seconds:
                        camera.counts["expired"] += 1
                        self._withdraw(camera, at, "stale_frame")
                        continue
                    sequence = camera.allocate()  # allocated BEFORE any work starts
                    do_check = (
                        camera.spec.trust_mode == "qualified" and camera.view.due(at)
                    )
                    if do_check:
                        camera.view.begin(at)
                    camera.job = (
                        sequence,
                        camera.stream,
                        event,
                        captured,
                        perf_counter(),
                    )
                    camera.future = worker.submit(
                        _work,
                        camera.spec,
                        camera.stream,
                        camera.view.verified(at),
                        camera.session.policy.max_gap_seconds,
                        event,
                        captured,
                        at,
                        do_check,
                        self.pools[self.cameras.index(camera)],
                        live,
                        self.clock,
                    )
                    camera.counts["dispatched"] += 1
                    progressed = True
                if not live and not any(c.future is not None for c in self.cameras):
                    heads, ready = [], True
                    for current_camera, current_pump in zip(self.cameras, self.pumps):
                        if current_camera.finished:
                            continue
                        _, _, _, current_ended, current_pending = current_pump.status()
                        if current_pending is None:
                            ready &= current_ended
                        else:
                            try:
                                heads.append(
                                    current_camera.mapping.map(current_pending[1])
                                )
                            except ValueError, TypeError, AttributeError:
                                ready = False
                    if heads and ready:
                        at = max(at, min(heads))
                        progressed = True
                if live and perf_counter() - getattr(self, "_last_publish", 0.0) >= 0.5:
                    self._publish("heartbeat", at)
                    self._last_publish = perf_counter()
                if not progressed:
                    self.stop_requested.wait(0.01)
        finally:
            self.stop_requested.set()
            if live:
                at = self.clock()
            try:
                publication_errors = []
                for camera in self.cameras:
                    if not camera.finished:
                        try:
                            self._withdraw(camera, at, "stopped")
                        except Exception as error:
                            self.registry.invalidate(*camera.key)
                            publication_errors.append(error)
                if publication_errors:
                    raise ExceptionGroup("Stop publication failed", publication_errors)
            finally:
                # Always release native resources, including after a writer error.
                errors = []
                for pump in self.pumps:
                    try:
                        pump.close()
                    except Exception as error:
                        errors.append(error)
                worker.shutdown(wait=True, cancel_futures=True)
                for camera in self.cameras:
                    if camera.future is not None:
                        camera.counts["discarded"] += 1
                    camera.future = camera.job = None
                if errors:
                    raise ExceptionGroup("Source shutdown failed", errors)
        result = self._publish("runtime_stopped", at)
        result["elapsed_seconds"] = perf_counter() - started
        result["model_load_seconds"] = model_load_seconds
        result["registration_acceleration"] = acceleration
        result["model_instances"] = sum(
            len(p._models) for p in {id(p): p for p in self.pools}.values()
        )
        result["model_devices"] = [
            model.device_report()
            for pool in {id(p): p for p in self.pools}.values()
            for model in pool._models.values()
            if callable(getattr(model, "device_report", None))
        ]
        result["loading_errors"] = {
            str(i): str(error) for i, error in loading_errors.items()
        }
        processing_seconds = max(
            result["elapsed_seconds"]
            - model_load_seconds
            - acceleration["warmup_seconds"],
            1e-9,
        )
        rates = {}
        for camera in self.cameras:
            parking_id, camera_id = camera.key
            rates.setdefault(parking_id, {})[camera_id] = (
                camera.counts["completed"] / processing_seconds
            )
        result["throughput_samples_per_second"] = rates
        result["throughput_total_samples_per_second"] = (
            sum(c.counts["completed"] for c in self.cameras) / processing_seconds
        )
        return result

    def _complete(self, camera, at):
        future, camera.future = camera.future, None
        sequence, stream, event, captured, started = camera.job
        camera.job = None
        camera.latencies.append(perf_counter() - started)
        current = getattr(camera.spec.source, "is_current", None)
        if current is not None and not current(event):
            camera.counts["discarded"] += 1
            self._withdraw(camera, at, "source_generation_changed")
            return
        if stream != camera.stream or sequence < camera.sequence - 1:
            camera.counts["discarded"] += 1
            self._publish("result_discarded", at, camera, bundle_sequence=sequence)
            return
        try:
            integrity, result, timings = future.result()
            if (at - captured).total_seconds() >= camera.session.policy.max_gap_seconds:
                camera.counts["expired"] += 1
                self._withdraw(camera, at, "inference_expired")
                return
            if integrity is not None:
                camera.view.finish(integrity, captured, at)
            if camera.spec.trust_mode == "qualified":
                if not camera.view.verified(at):
                    camera.counts["gated"] += 1
                    self._withdraw(camera, at, "view_unverified")
                    return
                result = replace(
                    result, request=replace(result.request, evaluated_at=at)
                )
                camera.session.apply(result, at, event.pts_seconds)
            else:
                tracking_time = (
                    captured.timestamp()
                    if camera.mapping.kind == "host_utc"
                    else event.pts_seconds
                )
                rows = camera.session.assess(result, tracking_time)
                camera.session.apply(
                    rows,
                    replace(event.frame, captured_at=captured),
                    at=at,
                    source_id=camera.spec.source_id,
                )
            states = [
                state
                for slot, state in camera.session.states.items()
                if slot not in camera.spec.diagnostic_slot_ids
            ]
            self.registry.observe(
                stream,
                states,
                bundle_sequence=sequence,
                view_status=camera.view.status,
                view_valid_until=camera.view.valid_until,
                at=at,
            )
            camera.counts["completed"] += 1
            if camera.spec.trust_mode == "demonstration" or result.status == "observed":
                camera.counts["successful_inferences"] += 1
            elif result.status == "inference_error":
                camera.counts["inference_errors"] += 1
            else:
                camera.counts["gated"] += 1
            if self.mode != "offline":
                camera.ages.append((at - captured).total_seconds())
            camera.health = "streaming"
            frame_result = {
                "configuration_revision": camera.stream.configuration_revision,
                "configuration_sha256": camera.stream.configuration_sha256,
                "trust_mode": camera.spec.trust_mode,
                "precision": camera.spec.precision,
                "session_id": stream.session_id,
                "source_id": camera.spec.source_id,
                "image_sha256": sha256(
                    np.ascontiguousarray(event.frame.image)
                ).hexdigest(),
                "raw": (
                    result.to_document()
                    if camera.spec.trust_mode == "qualified"
                    else rows
                ),
                "detections": [d.to_record() for d in result.detections],
                "temporal": {
                    slot: dict(
                        state=state.estimated_state,
                        status=state.status,
                        valid_until=(
                            expiry.isoformat()
                            if (
                                expiry := estimate_valid_until(
                                    state, camera.session.policy
                                )
                            )
                            else None
                        ),
                        diagnostic_only=slot in camera.spec.diagnostic_slot_ids,
                    )
                    for slot, state in camera.session.states.items()
                },
            }
            self._publish(
                "observation",
                at,
                camera,
                bundle_sequence=sequence,
                source_pts_seconds=event.pts_seconds,
                source_sequence=event.frame.sequence,
                timing_seconds=timings,
                frame_result=frame_result,
            )
            operator_frame.offer(camera, event, captured, frame_result)
        except Exception as error:
            camera.counts["failed"] += 1
            self._withdraw(camera, at, "processing_error")
            self._publish(
                "camera_error",
                at,
                camera,
                error=type(error).__name__,
                detail=str(error),
            )
