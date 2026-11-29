"""Inference contracts shared by the two Occupancy execution modes."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Protocol

from parkvision.capture.frame import Frame
from parkvision.domain.slot_projection import SlotProjection
from parkvision.domain.types import ParkingSlotId


@dataclass(frozen=True, slots=True)
class VehicleDetection:
    bbox: tuple[float, float, float, float]
    score: float
    category: str

    def __post_init__(self):
        box = self.bbox
        if (
            type(self.score) not in (int, float)
            or not isfinite(self.score)
            or not 0 <= self.score <= 1
            or len(box) != 4
            or any(type(v) not in (int, float) or not isfinite(v) for v in box)
            or box[2] <= box[0]
            or box[3] <= box[1]
            or not isinstance(self.category, str)
        ):
            raise ValueError("Invalid detector output")

    @classmethod
    def from_record(cls, record):
        try:
            return cls(tuple(record["bbox"]), record["score"], record["category"])
        except (KeyError, TypeError) as error:
            raise ValueError("Invalid detector output") from error

    def to_record(self):
        return {"bbox": list(self.bbox), "score": self.score, "category": self.category}


@dataclass(frozen=True, slots=True)
class InferenceResult:
    probabilities: Mapping[ParkingSlotId, float]
    detections: tuple[VehicleDetection, ...]

    @classmethod
    def from_ordered_scores(
        cls, projections: Sequence[SlotProjection], scores, detections
    ):
        if len(scores) != len(projections):
            raise ValueError("Per-slot output does not cover exactly the camera ROIs")
        probabilities = {
            projection.parking_slot_id: score
            for projection, score in zip(projections, scores, strict=True)
        }
        return cls(probabilities, tuple(detections))


class OccupancyModel(Protocol):
    def predict_frame(
        self,
        frame: Frame,
        projections: Sequence[SlotProjection],
        *,
        timings: dict[str, float] | None = None,
    ) -> InferenceResult: ...


def predict_frame(
    models: OccupancyModel,
    frame: Frame,
    projections: Sequence[SlotProjection],
    *,
    timings: dict[str, float] | None = None,
) -> InferenceResult:
    """Check ROI identity and adapt callers that still supply positional results."""
    predict = getattr(models, "predict_frame", None)
    if predict is not None:
        result = predict(frame, projections, timings=timings)
        if (
            not isinstance(result, InferenceResult)
            or not isinstance(result.probabilities, Mapping)
            or not isinstance(result.detections, tuple)
            or any(
                not isinstance(detection, VehicleDetection)
                for detection in result.detections
            )
        ):
            raise ValueError("Expected a typed Occupancy inference result")
    else:
        if timings is None:
            scores, detections = models.predict(frame, projections)
        else:
            scores, detections = models.predict(frame, projections, timings=timings)
        result = InferenceResult.from_ordered_scores(
            projections, scores, (VehicleDetection.from_record(d) for d in detections)
        )
    ids = {projection.parking_slot_id for projection in projections}
    if result.probabilities.keys() != ids or len(ids) != len(projections):
        raise ValueError("Per-slot output does not cover exactly the camera ROIs")
    return result
