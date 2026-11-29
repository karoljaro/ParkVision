import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from threading import Event, get_ident
from time import monotonic, sleep

import cv2
import numpy as np
import pytest

from parkvision.demonstration import demonstrate_video
from parkvision import demonstration
from parkvision.capture.occupancy_output import DemonstrationOutput, LiveOutput
from parkvision.capture.occupancy_source import FrameEvent
from parkvision.detection.assignment_continuity import AssignmentContinuity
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
        writer.write(np.full_like(image, (i * 40) % 256))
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


@pytest.mark.parametrize("confirmed_arrival", [True, False])
def test_assigned_occupied_withdraws_free_without_confirming_one_frame(
    tmp_path, confirmed_arrival
):
    inputs = _make_inputs(tmp_path, frames=7)

    class ArrivingVehicle(Model):
        def predict(self, frame, projections):
            present = frame.sequence >= 3 if confirmed_arrival else frame.sequence == 3
            return ([0.99], [detect([12, 5, 44, 36])]) if present else ([0.01], [])

    result = demonstrate_video(**inputs, model_loader=ArrivingVehicle)
    frames = _journal(inputs["directory"], result["run_id"])[1:-1]
    rows = [frame["slots"][0] for frame in frames]
    assert rows[2]["estimate"] == "free"
    assert rows[3]["raw"] == "occupied" and rows[3]["assigned"] == [0]
    assert rows[3]["estimate"] == rows[4]["estimate"] == "unknown"
    if confirmed_arrival:
        assert rows[5]["estimate"] == "occupied"
    else:
        assert rows[5]["estimate"] == "unknown" and rows[6]["estimate"] == "free"


def test_demo_preserves_previous_owner_when_contact_proxy_disagrees(
    tmp_path, monkeypatch
):
    inputs = _make_inputs(tmp_path, frames=7)
    annotation = json.loads(inputs["annotation"].read_text())
    annotation["shapes"][0]["points"] = [[10, 10], [40, 10], [40, 32], [10, 32]]
    inputs["annotation"].write_text(json.dumps(annotation))
    inputs["annotation_sha256"] = sha256(inputs["annotation"].read_bytes()).hexdigest()

    class ReversingVehicle(Model):
        def predict(self, frame, projections):
            if frame.sequence <= 3:
                return [0.99], [detect([10, 0, 40, 34])]
            return [0.01], [
                (
                    detect([10, 16, 40, 48], "truck")
                    if frame.sequence == 4
                    else detect([10, 16, 40, 48])
                )
            ]

    rendered_captions = []
    put_text = cv2.putText

    def capture_caption(image, title, *args):
        rendered_captions.append(title)
        return put_text(image, title, *args)

    monkeypatch.setattr(cv2, "putText", capture_caption)
    result = demonstrate_video(**inputs, model_loader=ReversingVehicle)
    assert "#1 truck" in rendered_captions
    frames = _journal(inputs["directory"], result["run_id"])[1:-1]
    rows = [frame["slots"][0] for frame in frames]
    assert rows[3]["estimate"] == "occupied"
    assert all(r["raw"] == "unknown" and r["tracked"] == [0] for r in rows[4:])
    assert all(r["reason"] == "tracked_vehicle_leaving_slot" for r in rows[4:])
    assert all(
        r["estimate"] == "occupied" and r["temporal"] == "held" for r in rows[4:]
    )


def _departure_inputs(tmp_path, *, neighbor=False):
    inputs = _make_inputs(tmp_path, frames=9)
    annotation = json.loads(inputs["annotation"].read_text())
    (original,) = annotation["shapes"]
    original["points"] = [[3, 3], [23, 3], [23, 23], [3, 23]]
    if neighbor:
        annotation["shapes"].append(
            {
                **original,
                "label": "neighbor",
                "description": "R02",
                "points": [[3, 34.5], [23, 34.5], [23, 45], [3, 45]],
            }
        )
    inputs["annotation"].write_text(json.dumps(annotation))
    inputs["annotation_sha256"] = sha256(inputs["annotation"].read_bytes()).hexdigest()
    return inputs


@pytest.mark.parametrize("reverse_order", [False, True])
def test_duplicate_departure_boxes_do_not_make_free_depend_on_order(
    tmp_path, reverse_order
):
    inputs = _departure_inputs(tmp_path)
    # Equally close to the previous bbox, with 31% and 29% ROI coverage.
    aliases = [detect([5, 15.25, 21, 41.25]), detect([5, 15.75, 21, 41.75])]
    if reverse_order:
        aliases.reverse()

    class ReversingVehicle(Model):
        def predict(self, frame, projections):
            if frame.sequence <= 3:
                return [0.99], [detect([5, 3, 21, 29])]
            if frame.sequence == 4:
                return [0.01], [detect([5, 15.5, 21, 41.5])]
            return [0.01], aliases if frame.sequence == 5 else []

    result = demonstrate_video(**inputs, model_loader=ReversingVehicle)
    frames = _journal(inputs["directory"], result["run_id"])[1:-1]
    rows = [frame["slots"][0] for frame in frames]
    assert (rows[5]["raw"], rows[5]["reason"]) == (
        "unknown",
        "tracked_vehicle_leaving_slot",
    )
    assert rows[5]["tracked"] == [int(reverse_order)]
    assert rows[7]["estimate"] == "unknown"
    assert (rows[8]["estimate"], rows[8]["temporal"]) == ("free", "stable")


@pytest.mark.parametrize("with_alias", [False, True])
def test_departure_box_cannot_veto_free_when_alias_is_assigned_to_neighbor(
    tmp_path, with_alias
):
    inputs = _departure_inputs(tmp_path, neighbor=True)
    unassigned = detect([5, 15.25, 21, 41.25])
    assigned_to_neighbor = detect([5, 15.75, 21, 41.75])

    class ReversingVehicle(Model):
        def predict(self, frame, projections):
            if frame.sequence <= 3:
                neighbor_score = 0.99 if frame.sequence == 3 else 0.01
                return [0.99, neighbor_score], [detect([5, 3, 21, 29])]
            if frame.sequence == 4:
                return [0.01, 0.99], [unassigned]
            detections = [assigned_to_neighbor]
            if with_alias and frame.sequence <= 6:
                detections.insert(0, unassigned)
            return [0.01, 0.99], detections

    result = demonstrate_video(**inputs, model_loader=ReversingVehicle)
    frames = _journal(inputs["directory"], result["run_id"])[1:-1]
    original, neighbor = frames[5]["slots"]
    assert neighbor["assigned"] == [int(with_alias)]
    assert neighbor["estimate"] == "occupied"
    assert (original["raw"], original["reason"]) == ("free", None)
    assert (frames[7]["slots"][0]["estimate"], frames[7]["slots"][0]["temporal"]) == (
        "free",
        "stable",
    )


def _continuity_row(raw="free", assigned=(), occluders=()):
    return {"raw": raw, "assigned": assigned, "occluders": occluders}


@pytest.mark.parametrize(
    "interruption", ["gap", "ambiguous", "bus", "assigned", "reset"]
)
def test_departure_track_is_lost_on_ambiguous_or_interrupted_identity(interruption):
    geometry = [projection("one", 0, 0, 100, 100), projection("two", 100, 0, 199, 100)]
    tracker = AssignmentContinuity(geometry, 200, 200, max_seconds=3)
    rows = {"one": _continuity_row("occupied", [0]), "two": _continuity_row()}
    assert tracker.observe(rows, [detect([20, 20, 70, 85])], 0, ["one"]) == {}
    rows["one"] = _continuity_row()
    candidates = [detect([20, 20, 70, 85])]
    pts = 1
    if interruption == "gap":
        pts = 2
    elif interruption == "ambiguous":
        candidates.append(detect([25, 20, 75, 85]))
        candidates[0] = detect([15, 20, 65, 85])
    elif interruption == "bus":
        candidates = [detect([20, 20, 70, 85], "bus")]
    elif interruption == "assigned":
        rows["two"] = _continuity_row("occupied", [0])
    else:
        tracker.clear()
    assert tracker.observe(rows, candidates, pts, []) == {}
    rows["two"] = _continuity_row()
    assert tracker.observe(rows, [detect([20, 20, 70, 85])], pts + 1, []) == {}


def test_continuity_expires_without_refresh_from_classifier_free():
    geometry = [projection("slot", 0, 0, 100, 100)]
    tracker = AssignmentContinuity(geometry, 200, 200, max_seconds=3)
    detection = [detect([10, 10, 75, 85])]
    tracker.observe({"slot": _continuity_row("occupied", [0])}, detection, 0, ["slot"])
    for pts in (1, 2, 3):
        assert tracker.observe({"slot": _continuity_row()}, detection, pts, []) == {
            "slot": 0
        }
    assert tracker.observe({"slot": _continuity_row()}, detection, 4, []) == {}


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


@pytest.mark.parametrize("prefetch", [True, False])
def test_decoder_keeps_one_event_ahead_only_with_prefetch(prefetch):
    decoded = []
    closed = []
    second_ready = Event()

    def source():
        try:
            for pts in range(3):
                decoded.append((pts, get_ident()))
                if pts == 1:
                    second_ready.set()
                yield FrameEvent("frame", pts_seconds=pts)
        finally:
            closed.append(get_ident())

    with closing(
        demonstration._VideoEvents(source(), lambda: None, prefetch=prefetch)
    ) as events:
        assert next(events).pts_seconds == 0
        if prefetch:
            assert second_ready.wait(timeout=2)
            assert [pts for pts, _ in decoded] == [0, 1]
        else:
            assert [pts for pts, _ in decoded] == [0]
            assert next(events).pts_seconds == 1
    assert len(closed) == 1 and closed[0] != get_ident()
    assert decoded == [(0, closed[0]), (1, closed[0])]


def test_paced_playback_withdraws_sample_that_missed_its_deadline(
    tmp_path, monkeypatch
):
    inputs = _make_inputs(tmp_path)
    now = 0.0
    monkeypatch.setattr(demonstration, "monotonic", lambda: now)

    class SlowModel(Model):
        def predict(self, frame, projections):
            nonlocal now
            if frame.sequence == 1:
                now = 1 + demonstration.DEMONSTRATION_TTL_SECONDS
            return super().predict(frame, projections)

    def advance(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(demonstration, "sleep", advance)
    with pytest.raises(RuntimeError, match="PTS playback budget"):
        demonstrate_video(**inputs, model_loader=SlowModel, pace=True)
    final = _current(inputs["directory"])
    assert final["status"] == "error" and final["reason"] == "playback_late"
    assert final["image_jpeg"] is None and final["slots"] == []
    journal = _journal(inputs["directory"], final["run_id"])
    assert [row["status"] for row in journal] == ["starting", "streaming", "error"]
    assert journal[1]["pts_seconds"] == 0
    with LiveOutput(inputs["directory"]):
        pass


@pytest.mark.parametrize(
    "phase",
    ["before_inference", "render", "serialization", "stage_sync", "journal_sync"],
)
def test_paced_deadline_prevents_late_replace(tmp_path, monkeypatch, phase):
    inputs = _make_inputs(tmp_path, frames=2)
    now = 0.0
    inferred = []
    replaced = []
    snapshot = inputs["directory"] / "demonstration.json"

    def advance(seconds):
        nonlocal now
        now += seconds

    class TrackModel(Model):
        def predict(self, frame, projections):
            inferred.append(frame.sequence)
            return super().predict(frame, projections)

    original_replace = os.replace
    original_dumps = json.dumps
    original_fsync = os.fsync
    original_render = demonstration._render

    def render(*args):
        result = original_render(*args)
        if phase == "render" and inferred == [0, 1]:
            advance(8.25)
        return result

    def track_replace(staged, target):
        doc = json.loads(staged.read_bytes())
        original_replace(staged, target)
        if target == snapshot and doc["pts_seconds"] is not None:
            replaced.append(doc["pts_seconds"])
            if phase == "before_inference":
                advance(9.25)

    def serialize(doc, **kwargs):
        if (
            phase == "serialization"
            and isinstance(doc, dict)
            and doc.get("pts_seconds") == 1
            and "image_jpeg" in doc
        ):
            advance(8.25)
        return original_dumps(doc, **kwargs)

    def sync(fd):
        original_fsync(fd)
        if inferred != [0, 1]:
            return
        path = os.readlink(f"/proc/self/fd/{fd}")
        if (
            phase == "stage_sync"
            and "/.snapshot." in path
            or phase == "journal_sync"
            and path.endswith(".jsonl")
        ):
            advance(8.25)

    monkeypatch.setattr(demonstration, "monotonic", lambda: now)
    monkeypatch.setattr(demonstration, "sleep", advance)
    monkeypatch.setattr(demonstration, "_render", render)
    monkeypatch.setattr(os, "replace", track_replace)
    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(json, "dumps", serialize)
    with pytest.raises(RuntimeError, match="playback_late"):
        demonstrate_video(**inputs, model_loader=TrackModel, pace=True)
    assert inferred == ([0] if phase == "before_inference" else [0, 1])
    assert replaced == [0]
    final = _current(inputs["directory"])
    assert final["status"] == "error" and final["reason"] == "playback_late"
    assert final["image_jpeg"] is None and final["slots"] == []
    assert "playback_deadline" not in final
    history = _journal(inputs["directory"], final["run_id"])
    assert history[-1]["status"] == "error"
    if phase == "journal_sync":
        assert history[-2]["pts_seconds"] == 1
        assert history[-2]["playback_deadline"]["monotonic_seconds"] == 9
    else:
        assert [r["pts_seconds"] for r in history] == [None, 0, None]
    assert not list(inputs["directory"].glob(".snapshot.*.tmp"))


@pytest.mark.parametrize("terminal_write_fails", [False, True])
def test_stop_withdraws_before_active_prefetch_releases_directory(
    tmp_path, monkeypatch, terminal_write_fails
):
    inputs = _make_inputs(tmp_path, frames=3)
    directory = inputs["directory"]
    snapshot = directory / "demonstration.json"
    decoding, inferencing, read_done, infer_done, stop = (Event() for _ in range(5))
    closed = []
    source = demonstration.VideoFileSource
    original_replace = os.replace

    def blocked_read(*args, **kwargs):
        owner = get_ident()
        with closing(iter(source(*args, **kwargs))) as frames:
            try:
                for event in frames:
                    if event.frame is not None and event.frame.sequence == 2:
                        decoding.set()
                        assert read_done.wait(5)
                    yield event
            finally:
                closed.append((owner, get_ident()))

    class BlockedModel(Model):
        def predict(self, frame, projections):
            if frame.sequence == 1:
                inferencing.set()
                assert infer_done.wait(5)
            return super().predict(frame, projections)

    def replace(staged, target):
        if (
            terminal_write_fails
            and json.loads(staged.read_bytes())["status"] == "stopped"
        ):
            raise PermissionError("terminal replacement denied")
        original_replace(staged, target)

    with monkeypatch.context() as patched, ThreadPoolExecutor(max_workers=1) as pool:
        patched.setattr(demonstration, "VideoFileSource", blocked_read)
        patched.setattr(os, "replace", replace)
        future = pool.submit(
            demonstrate_video,
            **inputs,
            model_loader=BlockedModel,
            stop_requested=stop.is_set,
        )
        try:
            assert inferencing.wait(2) and decoding.wait(2)
            first = _current(directory)
            assert first["status"] == "streaming" and first["pts_seconds"] == 0
            stop.set()
            infer_done.set()
            until = monotonic() + 2
            while monotonic() < until:
                if terminal_write_fails:
                    if not snapshot.exists():
                        break
                elif _current(directory)["status"] == "stopped":
                    break
                sleep(0.01)
            if terminal_write_fails:
                assert not snapshot.exists()
            else:
                terminal = _current(directory)
                assert terminal["status"] == "stopped"
                assert terminal["slots"] == [] and terminal["image_jpeg"] is None
            assert not future.done() and not closed
            with pytest.raises(BlockingIOError, match="owns output directory"):
                demonstrate_video(
                    **inputs, model_loader=lambda: pytest.fail("Loaded model")
                )
            journal = _journal(directory, first["run_id"])
            assert [r["status"] for r in journal] == [
                "starting",
                "streaming",
                "stopped",
            ]
        finally:
            infer_done.set()
            read_done.set()
        if terminal_write_fails:
            with pytest.raises(PermissionError, match="terminal replacement denied"):
                future.result(timeout=3)
        else:
            assert future.result(timeout=3)["status"] == "stopped"
    assert len(closed) == 1 and closed[0][0] == closed[0][1]
    result = demonstrate_video(**inputs, model_loader=Model)
    assert result["status"] == "eof" and result["run_id"] != first["run_id"]
    assert _current(directory)["run_id"] == result["run_id"]
    assert _journal(directory, first["run_id"]) == journal


@pytest.mark.parametrize("prefetch", [True, False])
def test_stop_while_waiting_for_first_read_publishes_terminal(
    prefetch, tmp_path, monkeypatch
):
    inputs = _make_inputs(tmp_path)
    entered, release, stop, terminal = (Event() for _ in range(4))
    publish = DemonstrationOutput.publish

    def read(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        yield FrameEvent("eof")

    def publish_terminal(output, event, snapshot, **kwargs):
        publish(output, event, snapshot, **kwargs)
        if event["status"] == "stopped":
            terminal.set()

    monkeypatch.setattr(demonstration, "VideoFileSource", read)
    monkeypatch.setattr(DemonstrationOutput, "publish", publish_terminal)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            demonstrate_video,
            **inputs,
            prefetch=prefetch,
            stop_requested=stop.is_set,
            model_loader=Model,
        )
        try:
            assert entered.wait(2)
            stop.set()
            assert terminal.wait(2) and not future.done()
            with pytest.raises(BlockingIOError):
                LiveOutput(inputs["directory"])
        finally:
            release.set()
        assert future.result(timeout=3)["status"] == "stopped"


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
