import json
import os
from datetime import timedelta
from hashlib import sha256
from threading import Event

import cv2
import numpy as np
import pytest

from parkvision.demonstration import demonstrate_video
from parkvision import demonstration
from parkvision.capture.occupancy_output import DemonstrationOutput, LiveOutput
from parkvision.capture.occupancy_source import FrameEvent
from parkvision.detection.occupancy_rules import assess_demonstration, assign_vehicles
from parkvision.domain.geometry import Point, Polygon
from parkvision.domain.slot_projection import SlotProjection
from parkvision.domain.temporal_occupancy import (
    SlotObservation,
    StreamKey,
    TemporalPolicy,
    initial_state,
    observe_draft_slot,
)


def projection(slot, x1, y1, x2, y2):
    return SlotProjection(
        "camera",
        slot,
        Polygon(
            tuple(
                Point(x / 199, y / 199)
                for x, y in [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
            )
        ),
    )


def detect(box, category="car"):
    return {"bbox": box, "score": 0.9, "category": category}


def test_vehicle_roof_spilling_into_neighbour_does_not_block_free():
    geometry = [projection("near", 0, 45, 199, 110), projection("far", 0, 0, 199, 45)]
    detections = [detect([25, 20, 120, 95])]
    rows = assess_demonstration(geometry, 200, 200, [0.99, 0.0], detections)
    assert rows["near"]["assigned"] == [0]
    assert rows["far"]["raw"] == "free"
    assert rows["far"]["competing"] == []


def test_ambiguous_vehicle_blocks_free_without_assigning_it_to_a_neighbour():
    geometry = [
        projection("left", 0, 0, 100, 150),
        projection("right", 100, 0, 199, 150),
    ]
    detections = [detect([39, 25, 161, 130])]
    assert assign_vehicles(geometry, 200, 200, detections) == {"left": [], "right": []}
    rows = assess_demonstration(geometry, 200, 200, [0.0, 0.99], detections)
    assert rows["left"]["raw"] == "unknown"
    assert rows["left"]["reason"] == "vehicle_overlaps_multiple_slots"
    assert rows["left"]["competing"] == [0]
    assert rows["right"]["raw"] == "occupied"
    assert rows["right"]["assigned"] == []


def test_large_vehicle_shadowing_slots_withholds_both_classifier_decisions():
    geometry = [projection("left", 20, 40, 50, 80), projection("right", 50, 40, 80, 80)]
    rows = assess_demonstration(
        geometry, 200, 200, [1.0, 0.0], [detect([0, 25, 130, 160], "bus")]
    )
    assert [row["reason"] for row in rows.values()] == [
        "possible_large_vehicle_occlusion"
    ] * 2
    assert all(
        row["occluders"] == [0] and row["raw"] == "unknown" for row in rows.values()
    )


@pytest.mark.parametrize(
    ("box", "expected", "reason"),
    [
        ([10, 10, 90, 110], "unknown", "vehicle_assignment_uncertain"),
        ([10, 20, 90, 103], "unknown", "model_conflict"),
        ([10, 5, 90, 170], "free", None),
    ],
)
def test_single_candidate_keeps_strong_unassigned_vehicle_evidence(
    box, expected, reason
):
    geometry = [projection("one", 0, 36, 100, 76)]
    rows = assess_demonstration(geometry, 200, 200, [0.01], [detect(box)])
    assert rows["one"]["raw"] == expected
    assert rows["one"]["reason"] == reason


def test_partial_exit_cannot_accumulate_free_evidence_until_the_vehicle_clears():
    geometry = [projection("one", 0, 36, 100, 76)]
    key = StreamKey("park", "camera", "one", 1, "a" * 64, "demonstration/test")
    origin = demonstration.PTS_ORIGIN
    policy = TemporalPolicy()
    state = initial_state(key, origin, trust_mode="demonstration")
    results = []
    for pts in range(9):
        if pts < 3:
            probability, det = 0.99, [detect([10, 20, 90, 103])]
        elif pts < 6:
            probability, det = 0.01, [detect([10, 10, 90, 110])]
        else:
            probability, det = 0.01, []
        row = assess_demonstration(geometry, 200, 200, [probability], det)["one"]
        at = origin + timedelta(seconds=pts)
        observation = SlotObservation(
            key, pts, at, at, row["raw"], row["reason"], "clip", None, False
        )
        state = observe_draft_slot(state, observation, at, policy).state
        results.append((row["raw"], state.estimated_state, state.status))
    assert results[2] == ("occupied", "occupied", "confirmed")
    assert results[3:6] == [("unknown", "occupied", "held")] * 3
    assert results[6:8] == [("free", "unknown", "unknown")] * 2
    assert results[8] == ("free", "free", "confirmed")


@pytest.mark.parametrize(
    ("width", "height", "category"),
    [(32, 65, "motorcycle"), (90, 40, "car"), (145, 120, "car")],
)
@pytest.mark.parametrize(
    ("roi", "expected", "reason"),
    [
        ((0, 0.10, 1, 0.549), "unknown", "vehicle_assignment_uncertain"),
        ((0.15, 0.45, 0.85, 0.6628), "unknown", "vehicle_assignment_uncertain"),
        ((0.15, 0.45, 0.85, 0.665), "unknown", "vehicle_assignment_uncertain"),
        ((0, 0.10, 1, 0.669), "unknown", "vehicle_assignment_uncertain"),
        ((0, 0.10, 1, 0.671), "unknown", "model_conflict"),
        ((0, 0.10, 1, 0.521), "unknown", "vehicle_assignment_uncertain"),
        (
            (0, 0.10, 1, 0.517),
            "free",
            None,
        ),  # Below minimum strip overlap for this ROI.
        ((0, 0, 1, 0.405), "free", None),  # Mostly roof, with a sliver of contact.
        ((0.88, 0.41, 1.17, 0.98), "free", None),  # Adjacent passing vehicle.
    ],
)
def test_free_veto_across_box_scales_and_assignment_boundaries(
    width, height, category, roi, expected, reason
):
    x1, y1, x2, y2 = roi
    geometry = [
        projection(
            "one", 20 + x1 * width, 20 + y1 * height, 20 + x2 * width, 20 + y2 * height
        )
    ]
    detections = [detect([20, 20, 20 + width, 20 + height], category)]
    row = assess_demonstration(geometry, 200, 200, [0.01], detections)["one"]
    assert (row["raw"], row["reason"]) == (expected, reason)


def test_vehicle_assigned_to_one_slot_can_veto_free_in_a_smaller_neighbour():
    geometry = [
        projection("primary", 10, 75, 110, 109),
        projection("small", 25, 51, 95, 72.28),
        projection("roof_only", 10, 10, 110, 40),
    ]
    detections = [detect([10, 10, 110, 110])]
    rows = assess_demonstration(geometry, 200, 200, [0.99, 0.01, 0.01], detections)
    assert rows["primary"]["assigned"] == [0]
    assert rows["primary"]["raw"] == "occupied"
    assert rows["small"]["assigned"] == []
    assert rows["small"]["uncertain"] == [0]
    assert rows["small"]["raw"] == "unknown"
    assert rows["roof_only"]["raw"] == "free"


def test_small_vehicle_in_large_roi_is_assigned_and_conflicts_with_free():
    geometry = [projection("large", 10, 10, 170, 160)]
    detections = [detect([60, 60, 80, 85], "motorcycle")]
    row = assess_demonstration(geometry, 200, 200, [0.01], detections)["large"]
    assert row["assigned"] == [0]
    assert (row["raw"], row["reason"]) == ("unknown", "model_conflict")


def _make_inputs(tmp_path, *, frames=6, camera_name="Camera", label="R01"):
    image = np.zeros((48, 64, 3), np.uint8)
    video = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 1, (64, 48))
    assert writer.isOpened()
    for i in range(frames):
        writer.write(np.full_like(image, i * 40))
    writer.release()
    reference = tmp_path / "reference.png"
    assert cv2.imwrite(str(reference), image)
    annotation = tmp_path / "draft.json"
    annotation.write_text(
        json.dumps(
            {
                "imagePath": reference.name,
                "imageHeight": 48,
                "imageWidth": 64,
                "parkvision": {
                    "task": "parking-slot-setup",
                    "parking_id": "park",
                    "parking_name": "Park",
                    "camera_id": "camera",
                    "camera_name": camera_name,
                    "revision": 1,
                    "image_sha256": sha256(reference.read_bytes()).hexdigest(),
                },
                "shapes": [
                    {
                        "label": "slot",
                        "description": label,
                        "shape_type": "polygon",
                        "points": [[2, 2], [60, 2], [60, 45], [2, 45]],
                    }
                ],
            }
        )
    )
    return dict(
        video=video,
        video_sha256=sha256(video.read_bytes()).hexdigest(),
        annotation=annotation,
        annotation_sha256=sha256(annotation.read_bytes()).hexdigest(),
        reference=reference,
        directory=tmp_path / "output",
        backend="acpds-rcnn",
    )


class Model:
    provenance = {
        "device_selection": {"selected": "cpu"},
        "per_slot": {"sha256": "a" * 64},
    }

    def predict(self, frame, projections):
        return [0.99 if frame.sequence < 3 else 0.0], []

    def device_report(self):
        return {"selected": "cpu"}


def _journal(directory, run_id):
    path = directory / "demonstration-runs" / f"{run_id}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def _current(directory):
    return json.loads((directory / "demonstration.json").read_bytes())


def test_video_stabilizes_by_pts_and_eof_clears_presentation(tmp_path):
    inputs = _make_inputs(tmp_path)
    result = demonstrate_video(**inputs, model_loader=Model)
    directory = inputs["directory"]
    journal = _journal(directory, result["run_id"])
    observations = journal[1:-1]
    assert result["frames"] == 6 and result["inference_errors"] == 0
    assert result["successful_inferences"] == 6 and result["status"] == "eof"
    assert [row["pts_seconds"] for row in observations] == list(range(6))
    assert [row["slots"][0]["estimate"] for row in observations] == [
        "unknown",
        "unknown",
        "occupied",
        "occupied",
        "occupied",
        "free",
    ]
    assert all(row["camera_integrity"] == "unverifiable" for row in journal)
    assert all("image_jpeg" not in row for row in journal)
    assert not (directory / "snapshot.json").exists()
    final = _current(directory)
    assert (
        final["status"] == "eof"
        and final["image_jpeg"] is None
        and final["slots"] == []
    )


def test_vehicle_conflict_withdraws_stable_free_until_three_new_clean_samples(tmp_path):
    inputs = _make_inputs(tmp_path, frames=7)

    class VehicleConflict(Model):
        def predict(self, frame, projections):
            detections = [detect([12, 5, 44, 36])] if frame.sequence == 3 else []
            return [0.01], detections

    result = demonstrate_video(**inputs, model_loader=VehicleConflict)
    observations = _journal(inputs["directory"], result["run_id"])[1:-1]
    rows = [observation["slots"][0] for observation in observations]
    assert (rows[2]["estimate"], rows[2]["temporal"]) == ("free", "stable")
    assert (rows[3]["raw"], rows[3]["reason"]) == ("unknown", "model_conflict")
    assert [(row["estimate"], row["temporal"]) for row in rows[3:6]] == [
        ("unknown", "unknown"),
    ] * 3
    assert (rows[6]["estimate"], rows[6]["temporal"]) == ("free", "stable")


def test_unpinned_video_is_rejected_before_model_loading(tmp_path):
    inputs = _make_inputs(tmp_path)
    inputs["video_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="pinned SHA-256"):
        demonstrate_video(**inputs, model_loader=lambda: pytest.fail("Loaded model"))
    final = _current(inputs["directory"])
    assert final["status"] == "error" and final["reason"] == "video_validation_failed"
    assert final["slots"] == [] and final["image_jpeg"] is None


def test_non_regular_video_fails_before_loading_models(tmp_path):
    inputs = _make_inputs(tmp_path)
    fifo = tmp_path / "video.mp4"
    os.mkfifo(fifo)
    inputs["video"] = fifo
    with pytest.raises(ValueError, match="regular video file"):
        demonstrate_video(**inputs, model_loader=lambda: pytest.fail("Loaded model"))
    assert _current(inputs["directory"])["reason"] == "video_validation_failed"


def test_model_load_failure_publishes_terminal_error_and_releases_lock(tmp_path):
    inputs = _make_inputs(tmp_path)

    def fail():
        raise RuntimeError("asset unavailable")

    with pytest.raises(RuntimeError, match="asset unavailable"):
        demonstrate_video(**inputs, model_loader=fail)
    final = _current(inputs["directory"])
    assert final["status"] == "error" and final["reason"] == "model_load_failed"
    assert final["slots"] == [] and final["image_jpeg"] is None
    with LiveOutput(inputs["directory"]):
        pass


def test_results_from_a_changed_file_are_discarded(tmp_path):
    inputs = _make_inputs(tmp_path)

    class ReplaceInput(Model):
        def predict(self, frame, projections):
            with inputs["video"].open("ab") as stream:
                stream.write(b"changed during inference")
            return super().predict(frame, projections)

    with pytest.raises(ValueError, match="Video changed"):
        demonstrate_video(**inputs, model_loader=ReplaceInput)
    final = json.loads((inputs["directory"] / "demonstration.json").read_bytes())
    assert final["status"] == "error" and final["slots"] == []
    assert final["image_jpeg"] is None


@pytest.mark.parametrize(
    ("frames", "expected_reason", "attempts"),
    [(2, "inference_no_success", 2), (6, "inference_repeated_failure", 3)],
)
def test_entire_inference_failure_is_not_eof(
    tmp_path, frames, expected_reason, attempts
):
    inputs = _make_inputs(tmp_path, frames=frames)

    class Broken(Model):
        def predict(self, frame, projections):
            raise RuntimeError("inference test failure")

    with pytest.raises(RuntimeError, match="inference"):
        demonstrate_video(**inputs, model_loader=Broken)
    final = _current(inputs["directory"])
    journal = _journal(inputs["directory"], final["run_id"])
    assert [row["status"] for row in journal] == [
        "starting",
        *(["degraded"] * attempts),
        "error",
    ]
    assert (
        final["reason"] == expected_reason
        and not final["slots"]
        and final["image_jpeg"] is None
    )
    assert (
        journal[-1]["successful_inferences"] == 0
        and journal[-1]["inference_errors"] == attempts
    )


def test_inference_recovers_and_status_after_eof_preserves_counts(tmp_path):
    inputs = _make_inputs(tmp_path)

    class Interrupted(Model):
        def predict(self, frame, projections):
            if frame.sequence == 1:
                raise RuntimeError("transient inference test failure")
            return super().predict(frame, projections)

    result = demonstrate_video(**inputs, model_loader=Interrupted)
    journal = _journal(inputs["directory"], result["run_id"])
    assert result["status"] == "eof" and result["successful_inferences"] == 5
    assert result["frames"] == 6 and result["inference_errors"] == 1
    assert [row["status"] for row in journal[1:4]] == [
        "streaming",
        "degraded",
        "streaming",
    ]
    assert journal[-1]["inference_errors"] == 1


def test_decode_failure_is_distinct_and_releases_source(tmp_path, monkeypatch):
    inputs = _make_inputs(tmp_path)
    closed = Event()

    def decoded_frames(*args, **kwargs):
        try:
            yield FrameEvent("disconnected", reason="invalid_video_pts")
        finally:
            closed.set()

    monkeypatch.setattr(demonstration, "VideoFileSource", decoded_frames)
    with pytest.raises(RuntimeError, match="invalid_video_pts"):
        demonstrate_video(**inputs, model_loader=Model)
    final = _current(inputs["directory"])
    assert final["status"] == "error" and final["reason"] == "invalid_video_pts"
    assert closed.is_set()


@pytest.mark.parametrize("phase", ["hashing", "configuration", "model", "playback"])
def test_operator_stop_covers_full_lifecycle_and_releases_lock(
    tmp_path, monkeypatch, phase
):
    inputs = _make_inputs(tmp_path)
    stopped = Event()
    source_closed = Event()

    def request_stop(*args):
        stopped.set()

    if phase == "hashing":
        pinned = demonstration._pinned_video_identity

        def hash_until_signal(video, digest, check_stop):
            def interrupted_checkpoint():
                request_stop()
                check_stop()

            return pinned(video, digest, interrupted_checkpoint)

        monkeypatch.setattr(demonstration, "_pinned_video_identity", hash_until_signal)
    if phase == "configuration":
        load_configuration = demonstration.load_labelme_configuration

        def load_then_stop(*args, **kwargs):
            result = load_configuration(*args, **kwargs)
            request_stop()
            return result

        monkeypatch.setattr(demonstration, "load_labelme_configuration", load_then_stop)
    if phase == "playback":
        source = demonstration.VideoFileSource

        def track_source(*args, **kwargs):
            try:
                yield from source(*args, **kwargs)
            finally:
                source_closed.set()

        monkeypatch.setattr(demonstration, "VideoFileSource", track_source)

    class StoppingModel(Model):
        def predict(self, frame, projections):
            if phase == "playback" and frame.sequence == 1:
                request_stop()
            return super().predict(frame, projections)

    def load_models():
        if phase == "model":
            request_stop()
        return StoppingModel()

    result = demonstrate_video(
        **inputs, model_loader=load_models, stop_requested=stopped.is_set
    )
    final = _current(inputs["directory"])
    assert (
        result["status"] == "stopped" and final["reason"] == "interrupted_by_operator"
    )
    assert final["slots"] == [] and final["image_jpeg"] is None
    assert result["successful_inferences"] == (2 if phase == "playback" else 0)
    if phase == "playback":
        assert source_closed.is_set()
    with LiveOutput(inputs["directory"]):
        pass


def test_failed_lock_acquisition_preserves_active_publisher(tmp_path):
    inputs = _make_inputs(tmp_path)
    directory = inputs["directory"]
    with LiveOutput(directory) as owner:
        owner.publish({"active": True}, {"active": True})
        with pytest.raises(BlockingIOError, match="owns output directory"):
            demonstrate_video(
                **inputs, model_loader=lambda: pytest.fail("Loaded model")
            )
        assert json.loads((directory / "snapshot.json").read_bytes()) == {
            "active": True
        }
        assert not (directory / "demonstration.json").exists()
        assert not (directory / "demonstration-runs").exists()


def test_journal_initialization_failure_with_ownership_withdraws_previous_demo(
    tmp_path,
):
    inputs = _make_inputs(tmp_path)
    directory = inputs["directory"]
    directory.mkdir()
    snapshot = directory / "demonstration.json"
    snapshot.write_bytes(b"previous demonstration")
    (directory / "demonstration-runs").write_bytes(b"wrong file type")
    qualified = directory / "snapshot.json"
    qualified.write_bytes(b"qualified publication")

    with pytest.raises(FileExistsError, match="demonstration-runs"):
        demonstrate_video(**inputs, model_loader=lambda: pytest.fail("Loaded model"))

    assert not snapshot.exists()
    assert qualified.read_bytes() == b"qualified publication"
    with LiveOutput(directory):
        pass


def test_failed_demo_lock_preserves_owner_snapshot_and_journal(tmp_path):
    inputs = _make_inputs(tmp_path)
    directory = inputs["directory"]
    with DemonstrationOutput(directory, "a" * 32) as active:
        active.publish({"active": True}, {"active": True})
        snapshot = (directory / active.snapshot_name).read_bytes()
        journal = (directory / active.journal_name).read_bytes()
        with pytest.raises(BlockingIOError, match="owns output directory"):
            demonstrate_video(
                **inputs, model_loader=lambda: pytest.fail("Loaded model")
            )
        assert (directory / active.snapshot_name).read_bytes() == snapshot
        assert (directory / active.journal_name).read_bytes() == journal
        assert len(list((directory / "demonstration-runs").iterdir())) == 1


def test_output_directory_must_exist_as_directory_before_taking_ownership(tmp_path):
    inputs = _make_inputs(tmp_path)
    directory = inputs["directory"]
    directory.write_bytes(b"belongs to the operator")

    with pytest.raises(FileExistsError):
        demonstrate_video(**inputs, model_loader=lambda: pytest.fail("Loaded model"))

    assert directory.read_bytes() == b"belongs to the operator"


def test_blocked_snapshot_replacement_withdraws_previous_demo(tmp_path, monkeypatch):
    inputs = _make_inputs(tmp_path)
    directory = inputs["directory"]
    directory.mkdir()
    snapshot = directory / "demonstration.json"
    snapshot.write_bytes(b"previous demonstration")

    def fail_replace(staged, target):
        assert target == snapshot
        raise PermissionError("replacement denied")

    monkeypatch.setattr("parkvision.capture.occupancy_output.os.replace", fail_replace)
    with pytest.raises(PermissionError, match="replacement denied"):
        demonstrate_video(**inputs, model_loader=lambda: pytest.fail("Loaded model"))

    assert not snapshot.exists()
    assert not list(directory.glob(".snapshot.*.tmp"))
    with LiveOutput(directory):
        pass


def test_profile_aggregates_and_restarts_preserve_each_journal(tmp_path):
    inputs = _make_inputs(tmp_path)
    directory = inputs["directory"]
    directory.mkdir()
    legacy = directory / "demonstration-events.jsonl"
    legacy.write_bytes(b'{"legacy": true}\n')

    class ProfiledModel(Model):
        def predict(self, frame, projections, *, timings):
            timings["inference_seconds"] = frame.sequence + 1
            return super().predict(frame, projections)

    first = demonstrate_video(**inputs, model_loader=ProfiledModel, profile=True)
    second = demonstrate_video(**inputs, model_loader=Model)
    assert first["profile"]["inference_seconds"] == {"count": 6, "mean": 3.5, "max": 6}
    assert second["profile"] is None and first["run_id"] != second["run_id"]
    assert legacy.read_bytes() == b'{"legacy": true}\n'
    for result in (first, second):
        journal = _journal(directory, result["run_id"])
        assert len(journal) == 8 and {row["run_id"] for row in journal} == {
            result["run_id"]
        }
    assert _current(directory)["run_id"] == second["run_id"]
