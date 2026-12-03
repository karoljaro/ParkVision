"""Run recorded occupancy estimates with draft geometry and separate publication."""

from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from hashlib import sha256
import os
from stat import S_ISREG
from time import monotonic, perf_counter, process_time, sleep
from uuid import uuid4

import cv2
import numpy as np

from .capture.occupancy_output import DemonstrationOutput
from .capture.occupancy_source import VideoFileSource
from .demonstration_snapshot import (
    DEMONSTRATION_KIND,
    DEMONSTRATION_TTL_SECONDS,
    display_text,
    playback_clock_id,
    sha256_digest,
    snapshot_fields,
    video_basename,
)
from .detection.assignment_continuity import AssignmentContinuity
from .detection.occupancy_rules import DEMONSTRATION_RULE, assess_demonstration
from .domain.temporal_occupancy import (
    SlotObservation,
    StreamKey,
    TemporalPolicy,
    initial_state,
    observe_draft_slot,
)
from .labelme_configuration import load_labelme_configuration
from .occupancy.inference import predict_frame
from .occupancy.geometry import CameraGeometry

# The clips' origin time is unknown. Temporal differences are computed from
# decoded PTS and the only capture clock exported is PTS.
PTS_ORIGIN = datetime(2000, 1, 1, tzinfo=timezone.utc)
MAX_CONSECUTIVE_INFERENCE_ERRORS = 3
COLORS = {
    "free": (170, 244, 56),
    "occupied": (82, 120, 255),
    "unknown": (219, 200, 151),
    "held": (39, 193, 249),
}


def _file_identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _render(image, outlines, labels, rows, detections):
    height, width = image.shape[:2]
    scale = min(1.0, 1280 / width, 960 / height)
    if scale < 1.0:
        canvas = cv2.resize(
            image,
            (round(width * scale), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        canvas = image.copy()

    def caption(text, x, y, color):
        x = min(max(4, x), max(4, canvas.shape[1] - 92))
        y = min(max(17, y), max(17, canvas.shape[0] - 4))
        cv2.putText(
            canvas,
            text,
            (x, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.50,
            (10, 15, 19),
            4,
            cv2.LINE_AA,
        )
        cv2.putText(
            canvas, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.50, color, 1, cv2.LINE_AA
        )

    detection_color = (240, 218, 130)
    relevant = {
        index
        for row in rows.values()
        for key in ("assigned", "competing", "uncertain", "occluders", "tracked")
        for index in row.get(key, ())
    }
    for index, detection in enumerate(detections):
        bounds = (canvas.shape[1] - 1, canvas.shape[0] - 1) * 2
        x1, y1, x2, y2 = np.rint(
            np.clip(np.array(detection.bbox) * scale, 0, bounds)
        ).astype(int)
        color = detection_color if index in relevant else (139, 130, 106)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 1, cv2.LINE_AA)
        if index in relevant:
            caption(f"#{index + 1} {detection.category}", x1, y1 - 4, color)

    for slot_id, points in outlines.items():
        row = rows[slot_id]
        color = COLORS["held" if row["temporal"] == "held" else row["estimate"]]
        vertices = np.rint(points * scale).astype(np.int32)
        cv2.polylines(canvas, [vertices], True, color, 2, cv2.LINE_AA)
        left = vertices[vertices[:, 1].argmax()]
        caption(labels[slot_id], int(left[0]), int(left[1]) + 15, color)
    ok, jpeg = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        raise RuntimeError("Could not encode the demonstration frame")
    return b64encode(jpeg).decode("ascii")


class _PlaybackStopped(Exception):
    pass


class _PlaybackLate(RuntimeError):
    pass


class _VideoEvents:
    """Own the iterator in one decoder thread and optionally read one event ahead."""

    def __init__(self, events, check_stop, *, prefetch):
        self.events = events
        self.check_stop = check_stop
        self.prefetch = prefetch
        self.decoder = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="demo-decode"
        )
        self.pending = None
        self.finished = False

    def __iter__(self):
        return self

    def __next__(self):
        if self.finished:
            raise StopIteration
        self.check_stop()
        if self.pending is None:
            self.pending = self.decoder.submit(next, self.events, None)
        while not self.pending.done():
            wait((self.pending,), timeout=0.1)
            self.check_stop()
        event = self.pending.result()
        self.pending = None
        self.check_stop()
        if event is None:
            self.finished = True
            raise StopIteration
        self.finished = event.kind != "frame"
        if self.prefetch and not self.finished:
            self.pending = self.decoder.submit(next, self.events, None)
        return event

    def cancel(self):
        if self.pending is not None:
            self.pending.cancel()

    def close(self):
        self.cancel()
        try:
            # A running native read must return before its iterator can be closed.
            self.decoder.submit(self.events.close).result()
        finally:
            self.decoder.shutdown(wait=True)


def _pinned_video_identity(video, digest, check_stop):
    observed = sha256()
    # Non-regular local paths such as FIFOs must not hold the runner open.
    fd = os.open(video, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not S_ISREG(metadata.st_mode):
            raise ValueError("Expected a regular video file")
        identity = _file_identity(metadata)
        while chunk := stream.read(1024 * 1024):
            check_stop()
            observed.update(chunk)
    check_stop()
    if observed.hexdigest() != digest:
        raise ValueError("Video differs from the pinned SHA-256")
    return identity


def demonstrate_video(
    video,
    video_sha256,
    annotation,
    annotation_sha256,
    reference,
    directory,
    model_loader,
    *,
    backend,
    detector_profile="standard",
    pace=False,
    profile=False,
    stop_requested=None,
    prefetch=True,
):
    """Play one pinned local video and preserve evidence in a per-run journal."""
    run_id = uuid4().hex
    started, cpu_started = perf_counter(), process_time()
    load_seconds = device = None
    profile_totals = {}
    processed = skipped = failures = successful = consecutive_failures = 0
    labels = {}
    status = "starting"
    base = {
        "schema_version": 1,
        "kind": DEMONSTRATION_KIND,
        "run_id": run_id,
        "camera": None,
        "video": None,
        "video_sha256": None,
        "draft_sha256": None,
        "backend": backend,
        "detector_profile": detector_profile,
        "rule": f"{DEMONSTRATION_RULE}:assignment-continuity-v1",
        "camera_integrity": "unverifiable",
    }

    def check_stop():
        if stop_requested is not None and stop_requested():
            raise _PlaybackStopped

    def check_video():
        if _file_identity(video.stat()) != identity:
            raise ValueError("Video changed during demonstration")

    def counters():
        return {
            "frames": processed,
            "successful_inferences": successful,
            "inference_errors": failures,
        }

    events = None
    deadline = None
    with DemonstrationOutput(directory, run_id) as output:

        def check_sample():
            check_stop()
            if deadline is not None and monotonic() >= deadline["monotonic_seconds"]:
                raise _PlaybackLate(
                    "Demonstration exceeded its PTS playback budget (playback_late). "
                    "Use --unpaced for offline playback."
                )

        def publish(
            new_status, *, pts=None, rows=None, image=None, reason=None, **evidence
        ):
            nonlocal status
            snapshot = {
                **base,
                "status": new_status,
                "reason": reason,
                "pts_seconds": pts,
                "published_at": datetime.now(timezone.utc).isoformat(),
                "slots": (
                    [
                        {"id": slot, "label": label, **rows[slot]}
                        for slot, label in labels.items()
                    ]
                    if rows is not None
                    else []
                ),
            }
            if rows is not None and deadline is not None:
                snapshot["playback_deadline"] = deadline
            current = {**snapshot, "image_jpeg": image}
            snapshot_fields(current)
            output.publish(
                {**snapshot, **evidence},
                current,
                check_current=check_sample if rows is not None else None,
            )
            status = new_status

        def publish_terminal(new_status, reason):
            if events is not None:
                events.cancel()
            try:
                publish(new_status, reason=reason, **counters())
            except (OSError, ValueError) as error:
                output.withdraw_snapshot(
                    f"Cannot publish demonstration {new_status}: {error}"
                )
                raise

        failure_reason = "publication_start_failed"
        try:
            check_stop()
            publish("starting")
            failure_reason = "video_validation_failed"
            base["video"] = video_basename(video.name)
            base["video_sha256"] = sha256_digest(video_sha256)
            identity = _pinned_video_identity(video, video_sha256, check_stop)
            check_video()

            failure_reason = "configuration_invalid"
            base["draft_sha256"] = sha256_digest(annotation_sha256)
            configuration = load_labelme_configuration(
                annotation, reference, reviewed_annotation_sha256=annotation_sha256
            )
            check_stop()
            (camera,) = configuration.cameras
            base["camera"] = display_text(camera.name)
            width, height = configuration.camera_image_sizes[camera.id]
            projections = CameraGeometry.from_configuration(
                configuration, camera.id, annotation_sha256
            )
            labels = {
                display_text(slot.id): display_text(slot.label or slot.id)
                for slot in configuration.slots
            }
            outlines = {
                p.parking_slot_id: np.float64([(v.x, v.y) for v in p.polygon.vertices])
                * (width - 1, height - 1)
                for p in projections
            }
            keys = {
                slot: StreamKey(
                    configuration.parking.id,
                    camera.id,
                    slot,
                    configuration.revision,
                    annotation_sha256,
                    f"demonstration/{run_id}",
                )
                for slot in labels
            }
            states = {
                slot: initial_state(key, PTS_ORIGIN, trust_mode="demonstration")
                for slot, key in keys.items()
            }
            policy = TemporalPolicy()
            continuity = AssignmentContinuity(
                projections, width, height, max_seconds=policy.unknown_hold_seconds
            )

            clock_id = None
            if pace:
                failure_reason = "playback_clock_unavailable"
                clock_id = playback_clock_id()

            failure_reason = "model_load_failed"
            check_stop()
            before_load = perf_counter()
            models = model_loader()
            load_seconds = perf_counter() - before_load
            check_stop()
            device = models.device_report()
            base["device"] = models.provenance["device_selection"]["selected"]
            base["checkpoint_sha256"] = models.provenance["per_slot"]["sha256"]

            media_start = None
            source = VideoFileSource(
                video,
                camera.id,
                PTS_ORIGIN,
                sample_hz=1,
                sampling="pts_grid",
                validate_skipped_frames=False,
            )
            events = _VideoEvents(iter(source), check_stop, prefetch=prefetch)
            for event in events:
                check_stop()
                skipped += event.skipped_frames
                if event.kind not in {"frame", "eof"}:
                    failure_reason = event.reason or "video_decode_failed"
                    raise RuntimeError(failure_reason)
                failure_reason = "video_changed_or_unavailable"
                check_video()
                if event.kind == "eof":
                    if not successful:
                        failure_reason = "inference_no_success"
                        raise RuntimeError("No demonstration inference succeeded")
                    failure_reason = "demonstration_failed"
                    device = models.device_report()
                    check_stop()
                    publish("eof", reason="end_of_file", **counters())
                    break
                pts = event.pts_seconds
                if pace:
                    if media_start is None:
                        media_start = monotonic() - pts
                    due = media_start + pts
                    deadline = {
                        "clock_id": clock_id,
                        "monotonic_seconds": due + DEMONSTRATION_TTL_SECONDS,
                    }
                    while (remaining := due - monotonic()) > 0:
                        sleep(min(remaining, 0.1))
                        check_stop()
                check_sample()
                frame = event.frame
                if frame.image.shape[:2] != (height, width):
                    failure_reason = "video_dimension_mismatch"
                    raise ValueError("Video dimensions differ from the draft geometry")

                failure_reason = "demonstration_failed"
                at = frame.captured_at
                timings = {}
                before_frame = perf_counter()
                image_hash = sha256(frame.image).hexdigest()
                if pace:
                    check_sample()
                reason = None
                try:
                    inference = predict_frame(
                        models, frame, projections, timings=timings if profile else None
                    )
                    detections = inference.detections
                    rows = assess_demonstration(
                        projections, width, height, inference.probabilities, detections
                    )
                    before_continuity = perf_counter() if profile else None
                    tracked = continuity.observe(
                        rows,
                        detections,
                        pts,
                        (
                            slot
                            for slot, state in states.items()
                            if state.estimated_state == "occupied"
                        ),
                    )
                    if before_continuity is not None:
                        timings["assignment_continuity_seconds"] = (
                            perf_counter() - before_continuity
                        )
                    for slot, index in tracked.items():
                        rows[slot].update(
                            raw="unknown",
                            reason="tracked_vehicle_leaving_slot",
                            tracked=[index],
                        )
                except OSError, ValueError, RuntimeError, cv2.error:
                    continuity.clear()
                    reason = "inference_error"
                    failures += 1
                    consecutive_failures += 1
                    detections = ()
                    rows = {
                        slot: dict(
                            raw="unknown",
                            reason=reason,
                            p_occupied=None,
                            assigned=[],
                            competing=[],
                            uncertain=[],
                            occluders=[],
                        )
                        for slot in labels
                    }
                else:
                    successful += 1
                    consecutive_failures = 0
                processed += 1
                check_sample()
                failure_reason = "video_changed_or_unavailable"
                check_video()
                failure_reason = "demonstration_failed"
                for slot, row in rows.items():
                    observation = SlotObservation(
                        key=keys[slot],
                        sequence=frame.sequence,
                        captured_at=at,
                        evaluated_at=at,
                        state=row["raw"],
                        unknown_reason=row["reason"],
                        source_id=video_sha256,
                        image_sha256=image_hash,
                        view_confirmed=False,
                        frame_status=reason or "observed",
                        visibility="partial" if row["occluders"] else "unassessed",
                    )
                    update = observe_draft_slot(
                        states[slot],
                        observation,
                        at,
                        policy,
                        free_veto=row["raw"] == "unknown"
                        and (
                            bool(row.get("tracked"))
                            or any(
                                row[field]
                                for field in (
                                    "assigned",
                                    "competing",
                                    "uncertain",
                                    "occluders",
                                )
                            )
                        ),
                        withdraw_free_on_occupied=row["raw"] == "occupied"
                        and bool(row["assigned"]),
                    )
                    if update.disposition != "accepted":
                        raise ValueError("Nonmonotonic demonstration observation")
                    states[slot] = state = update.state
                    row["estimate"] = state.estimated_state
                    row["temporal"] = (
                        "stable" if state.status == "confirmed" else state.status
                    )

                before_render = perf_counter()
                image = _render(frame.image, outlines, labels, rows, detections)
                check_sample()
                timings.update(
                    decode_seconds=event.decode_seconds,
                    render_seconds=perf_counter() - before_render,
                )
                publish(
                    "degraded" if reason else "streaming",
                    pts=pts,
                    rows=rows,
                    image=image,
                    reason=reason,
                    sequence=frame.sequence,
                    decoded_bgr_sha256=image_hash,
                    detections=[detection.to_record() for detection in detections],
                    timing_seconds=timings,
                )
                if profile:
                    timings["decode_through_publish_seconds"] = (
                        perf_counter() - before_frame + event.decode_seconds
                    )
                    for name, seconds in timings.items():
                        count, total, maximum = profile_totals.get(name, (0, 0.0, 0.0))
                        profile_totals[name] = (
                            count + 1,
                            total + seconds,
                            max(maximum, seconds),
                        )
                if consecutive_failures >= MAX_CONSECUTIVE_INFERENCE_ERRORS:
                    failure_reason = "inference_repeated_failure"
                    raise RuntimeError(
                        "Three consecutive demonstration inferences failed"
                    )
            else:
                failure_reason = "video_end_unverified"
                raise RuntimeError(
                    "Demonstration ended without a terminal source event"
                )
        except _PlaybackStopped, KeyboardInterrupt:
            publish_terminal("stopped", "interrupted_by_operator")
        except _PlaybackLate:
            publish_terminal("error", "playback_late")
            raise
        except Exception:
            publish_terminal("error", failure_reason)
            raise
        finally:
            if events is not None:
                try:
                    events.close()
                except Exception:
                    if status == "eof":
                        publish_terminal("error", "video_close_failed")
                    raise

    elapsed = perf_counter() - started
    return {
        **counters(),
        "run_id": run_id,
        "status": status,
        "skipped": skipped,
        "wall_seconds": elapsed,
        "process_cpu_seconds": process_time() - cpu_started,
        "model_load_seconds": load_seconds,
        "device": device,
        "observations_per_wall_second": processed / elapsed,
        "profile": (
            {
                name: {"count": count, "mean": total / count, "max": maximum}
                for name, (count, total, maximum) in profile_totals.items()
            }
            if profile
            else None
        ),
    }
