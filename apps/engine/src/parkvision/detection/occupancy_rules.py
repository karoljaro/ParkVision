"""Associate detected vehicles with saved image-space parking projections."""

from collections.abc import Mapping
from math import isfinite

import cv2
import numpy as np

from ..occupancy.inference import VehicleDetection
from ..occupancy.geometry import CameraGeometry

BASELINE_ID = "occupancy-offline-baseline-v1"
DEMONSTRATION_RULE = "lower-box-support-v2"
VEHICLE_TYPES = frozenset({"car", "bus", "truck", "motorcycle"})


def intersection_area(box, polygon):
    """Preserve the convex baseline and clip arbitrary simple ROIs when needed."""
    x1, y1, x2, y2 = box
    if cv2.isContourConvex(polygon):
        rectangle = np.float32([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])
        return max(0.0, float(cv2.intersectConvexConvex(rectangle, polygon)[0]))

    # Sutherland-Hodgman clipping against the four half-planes of the bbox.
    # Concave ROIs may create boundary bridges that cancel in the signed area.
    clipped = [tuple(point) for point in polygon.astype(float)]
    for axis, boundary, direction in ((0, x1, 1), (0, x2, -1), (1, y1, 1), (1, y2, -1)):
        if not clipped:
            return 0.0
        result = []
        previous = clipped[-1]
        previous_inside = direction * (previous[axis] - boundary) >= 0
        for current in clipped:
            current_inside = direction * (current[axis] - boundary) >= 0
            if current_inside != previous_inside:
                fraction = (boundary - previous[axis]) / (
                    current[axis] - previous[axis]
                )
                result.append(
                    tuple(a + fraction * (b - a) for a, b in zip(previous, current))
                )
            if current_inside:
                result.append(current)
            previous, previous_inside = current, current_inside
        clipped = result
    if len(clipped) < 3:
        return 0.0
    following = clipped[1:] + clipped[:1]
    return abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(clipped, following))) / 2


def assign_vehicles(projections, width, height, detections):
    assigned, _, _, _ = _vehicle_evidence(projections, width, height, detections)
    return assigned


def projection_polygons(projections, width, height):
    if isinstance(projections, CameraGeometry):
        if projections.image_size != (width, height):
            raise ValueError("Cached geometry dimensions differ")
        return projections.pixels
    return {
        p.parking_slot_id: np.array(
            [(v.x, v.y) for v in p.polygon.vertices], dtype=np.float32
        )
        * np.float32((width - 1, height - 1))
        for p in projections
    }


def _vehicle_evidence(projections, width, height, detections, *, demonstration=False):
    """Return assignment and optional evidence that makes a demo slot ambiguous."""
    polygons = projection_polygons(projections, width, height)
    assignments = {slot_id: [] for slot_id in polygons}
    competition = {slot_id: [] for slot_id in polygons}
    uncertain = {slot_id: [] for slot_id in polygons}
    occluders = {slot_id: [] for slot_id in polygons}
    if demonstration:
        areas = (
            projections.areas
            if isinstance(projections, CameraGeometry)
            else {slot_id: cv2.contourArea(poly) for slot_id, poly in polygons.items()}
        )
    for detection_id, detection in enumerate(detections):
        if not isinstance(detection, VehicleDetection):
            detection = VehicleDetection.from_record(detection)
        score, box = detection.score, detection.bbox
        if score < 0.60 or detection.category not in VEHICLE_TYPES:
            continue
        box_area = (box[2] - box[0]) * (box[3] - box[1])
        overlap = {
            slot_id: intersection_area(box, polygon)
            for slot_id, polygon in polygons.items()
        }
        if not demonstration:
            ranked = sorted(
                ((slot_id, area / box_area) for slot_id, area in overlap.items()),
                key=lambda item: item[1],
                reverse=True,
            )
            slot_id, best = ranked[0]
            second = ranked[1][1] if len(ranked) > 1 else 0.0
            if best > 0.15 and best - second > 0.08:
                assignments[slot_id].append(detection_id)
            continue

        # Use a lower central strip as a proxy for road contact. The upper
        # box can include a roof projected over an unrelated parking space.
        x1, y1, x2, y2 = box
        dx, dy = x2 - x1, y2 - y1
        lower = (x1 + 0.15 * dx, y1 + 0.4 * dy, x2 - 0.15 * dx, y2)
        lower_area = 0.42 * box_area
        contact = {
            slot: intersection_area(lower, polygons[slot])
            for slot, area in overlap.items()
            if area > 0
        }
        # Assignment compares candidates on the same scale: the vehicle strip.
        candidates = sorted(
            (slot for slot in contact if overlap[slot] / box_area > 0.15),
            key=contact.__getitem__,
            reverse=True,
        )
        assigned_slot = None
        if candidates:
            slot = candidates[0]
            best = contact[slot] / lower_area
            second = contact[candidates[1]] / lower_area if len(candidates) > 1 else 0.0
            if best >= 0.45 and best - second >= 0.20:
                assigned_slot = slot
                assignments[slot].append(detection_id)

        for slot, area in contact.items():
            roi_area = areas[slot]
            if (
                len(candidates) > 1
                and slot in candidates
                and area >= 0.10 * lower_area
                and overlap[slot] >= 0.10 * roi_area
            ):
                competition[slot].append(detection_id)
            elif (
                slot != assigned_slot
                and overlap[slot] >= 0.30 * roi_area
                and area >= 0.20 * min(roi_area, lower_area)
            ):
                # For a veto, evaluate every intersected ROI. Normalize contact
                # to the smaller region so a distant slot can veto a large bbox.
                uncertain[slot].append(detection_id)
            if (
                detection.category in {"bus", "truck"}
                and box_area > 1.5 * roi_area
                and overlap[slot] >= 0.30 * roi_area
            ):
                occluders[slot].append(detection_id)
    return assignments, competition, uncertain, occluders


def assess_demonstration(projections, width, height, probabilities, detections):
    assignments, competition, uncertain, occluders = _vehicle_evidence(
        projections, width, height, detections, demonstration=True
    )
    results = {}
    if not isinstance(probabilities, Mapping):
        probabilities = {
            p.parking_slot_id: score
            for p, score in zip(projections, probabilities, strict=True)
        }
    for projection in projections:
        slot_id = projection.parking_slot_id
        probability = probabilities[slot_id]
        assigned = assignments[slot_id]
        state, reason = classify(probability, assigned)
        if occluders[slot_id]:
            state, reason = "unknown", "possible_large_vehicle_occlusion"
        elif state == "free" and competition[slot_id]:
            state, reason = "unknown", "vehicle_overlaps_multiple_slots"
        elif state == "free" and uncertain[slot_id]:
            state, reason = "unknown", "vehicle_assignment_uncertain"
        results[slot_id] = {
            "raw": state,
            "reason": reason,
            "p_occupied": probability,
            "assigned": assigned,
            "competing": competition[slot_id],
            "uncertain": uncertain[slot_id],
            "occluders": occluders[slot_id],
        }
    return results


def classify(probability, detector_ids):
    if (
        type(probability) not in (float, int)
        or not isfinite(probability)
        or not 0 <= probability <= 1
    ):
        raise ValueError("Invalid per-slot score")
    if probability >= 0.90:
        return "occupied", None
    if probability <= 0.10:
        if detector_ids:
            return "unknown", "model_conflict"
        return "free", None
    return "unknown", "low_confidence"
