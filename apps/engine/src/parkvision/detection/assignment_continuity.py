"""Bounded vehicle association for the recorded demonstration."""

from dataclasses import dataclass, replace

import cv2

from ..occupancy.inference import VehicleDetection
from .occupancy_rules import VEHICLE_TYPES, intersection_area, projection_polygons

_MIN_IOU = 0.30
_AMBIGUITY_MARGIN = 0.10
_ALIAS_IOU = 0.85
_MAX_SAMPLE_GAP_SECONDS = 1.5
_MIN_ROI_COVERAGE = 0.30


@dataclass(frozen=True, slots=True)
class _Owner:
    box: tuple
    category: str
    seen_at: float
    assigned_at: float


def _iou(a, b):
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    overlap = width * height
    return overlap / (
        (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - overlap
    )


def _compatible_category(previous, current):
    return previous == current or (
        previous in ("car", "truck") and current in ("car", "truck")
    )


class AssignmentContinuity:
    """Remember the last reliable owner, then briefly follow its current box.

    A match can only veto a new free candidate for the original slot. Each
    clip starts from empty history and unmatched owners are discarded.
    """

    def __init__(self, projections, width, height, *, max_seconds):
        self._polygons = projection_polygons(projections, width, height)
        self._areas = {
            slot: cv2.contourArea(poly) for slot, poly in self._polygons.items()
        }
        self._max_seconds = max_seconds
        self._owners = {}

    def clear(self):
        self._owners.clear()

    def observe(self, rows, detections, pts, occupied_slots):
        """Return current detection indices supporting each departing owner."""
        # Historical callers can still pass detection records from saved runs.
        detections = tuple(
            detection
            if isinstance(detection, VehicleDetection)
            else VehicleDetection.from_record(detection)
            for detection in detections
        )
        candidates = [
            (index, det)
            for index, det in enumerate(detections)
            if det.category in VEHICLE_TYPES and det.score >= 0.60
        ]
        assignments = {
            index: slot for slot, row in rows.items() for index in row["assigned"]
        }
        claims = {}
        by_detection = {}
        for slot, owner in self._owners.items():
            if (
                not 0 < pts - owner.seen_at <= _MAX_SAMPLE_GAP_SECONDS
                or pts - owner.assigned_at > self._max_seconds
                or rows[slot]["occluders"]
            ):
                continue
            ranked = []
            for index, det in candidates:
                if not _compatible_category(owner.category, det.category):
                    continue
                overlap = _iou(owner.box, det.bbox)
                if overlap >= _MIN_IOU:
                    ranked.append((overlap, index))
                    by_detection.setdefault(index, []).append((overlap, slot))
            if not ranked:
                continue
            # Break IoU ties with detection data so reordering aliases cannot
            # change which geometry is used to refresh the track or veto free.
            ranked.sort(
                key=lambda match: (
                    -match[0],
                    -detections[match[1]].score,
                    tuple(detections[match[1]].bbox),
                    detections[match[1]].category,
                )
            )
            best, index = ranked[0]
            box = detections[index].bbox
            if any(
                best - overlap <= _AMBIGUITY_MARGIN
                and _iou(box, detections[other].bbox) < _ALIAS_IOU
                for overlap, other in ranked[1:]
            ):
                continue
            claims[slot] = index

        unambiguous = {}
        for slot, index in claims.items():
            possessors = sorted(by_detection[index], reverse=True)
            if possessors[0][1] != slot or (
                len(possessors) > 1
                and possessors[0][0] - possessors[1][0] <= _AMBIGUITY_MARGIN
            ):
                continue
            if assignments.get(index, slot) != slot:
                continue
            # An unassigned copy must not bypass another slot's current assignment.
            box = detections[index].bbox
            if any(
                other_slot != slot
                and _iou(box, detections[other].bbox) >= _ALIAS_IOU
                for other, other_slot in assignments.items()
            ):
                continue
            unambiguous[slot] = index

        refreshed = {}
        vetoes = {}
        for slot, index in unambiguous.items():
            box = tuple(detections[index].bbox)
            if any(
                other_slot != slot
                and _iou(box, detections[other].bbox) >= _ALIAS_IOU
                for other_slot, other in unambiguous.items()
            ):
                continue
            refreshed[slot] = replace(self._owners[slot], box=box, seen_at=pts)
            if rows[slot]["raw"] == "free" and (
                intersection_area(box, self._polygons[slot])
                >= _MIN_ROI_COVERAGE * self._areas[slot]
            ):
                vetoes[slot] = index

        for slot in occupied_slots:
            row = rows[slot]
            if row["raw"] == "occupied" and len(row["assigned"]) == 1:
                index = row["assigned"][0]
                det = detections[index]
                refreshed[slot] = _Owner(tuple(det.bbox), det.category, pts, pts)
        self._owners = refreshed
        return vetoes
