"""Observe saved parking ROIs with an explicitly selected local occupancy model."""

import argparse
from collections.abc import Sequence
import json
import math
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np

from parkvision.capture.frame import Frame
from parkvision.configuration import (
    ParkingConfiguration,
    load_configuration,
)
from parkvision.domain.slot_projection import SlotProjection
from parkvision.domain.temporal_occupancy import Occupancy, SlotObservation, StreamKey
from parkvision.domain.types import CameraId, ParkingSlotId

from parkvision.occupancy.inference import VehicleDetection, predict_frame
from parkvision.occupancy.models import MODEL_CHOICES, load_models
from parkvision.detection.occupancy_rules import (
    BASELINE_ID,
    assign_vehicles,
    classify,
)


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Expected an ISO 8601 timestamp") from error
    if result.utcoffset() is None:
        raise argparse.ArgumentTypeError("Timestamp must include its UTC offset")
    return result.astimezone(timezone.utc)


def positive_seconds(value):
    try:
        result = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "Expected a positive number of seconds"
        ) from error
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("Expected a positive number of seconds")
    return result


def sequence_number(value):
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Expected an integer sequence") from error
    if number < 0:
        raise argparse.ArgumentTypeError("Sequence must be nonnegative")
    return number


def input_reason(
    image,
    camera_id,
    configuration,
    captured_at,
    evaluated_at,
    max_age_seconds,
    view_confirmed,
):
    if image is None:
        return "invalid_frame"
    h, w = image.shape[:2]
    if (w, h) != configuration.camera_image_sizes[camera_id]:
        return "dimension_mismatch"
    configuration.projections_for_camera(camera_id, image_width=w, image_height=h)
    if not view_confirmed:
        return "view_unverified"
    if captured_at is None:
        return "missing_capture_time"
    age = (evaluated_at - captured_at).total_seconds()
    if age < 0:
        return "future_frame"
    if age > max_age_seconds:
        return "stale_frame"
    return None


@dataclass(frozen=True, slots=True)
class ObservationSetup:
    configuration: ParkingConfiguration
    configuration_sha256: str
    camera_id: str
    projections: Sequence[SlotProjection]

    @classmethod
    def read(cls, path, camera_id):
        config_bytes = path.read_bytes()
        configuration = load_configuration(path)
        if path.read_bytes() != config_bytes:
            raise ValueError("Configuration changed during reading")
        if camera_id not in configuration.camera_image_sizes:
            raise ValueError(f"Unknown camera in configuration: {camera_id}")
        from parkvision.occupancy.geometry import CameraGeometry

        projections = CameraGeometry.from_configuration(
            configuration, camera_id, sha256(config_bytes).hexdigest()
        )
        if not projections:
            raise ValueError("No configured slot projections for this camera")
        return cls(
            configuration, sha256(config_bytes).hexdigest(), camera_id, projections
        )


@dataclass(frozen=True, slots=True)
class ObservationRequest:
    session_id: str
    sequence: int
    captured_at: datetime | None
    evaluated_at: datetime
    max_age_seconds: float
    view_confirmed: bool
    model: str
    image_source: str
    image_sha256: str | None
    unreadable_slot_ids: frozenset[str] = frozenset()
    evaluation_clock: str = "provided"


@dataclass(frozen=True, slots=True)
class SlotEvaluation:
    state: Occupancy
    unknown_reason: str | None
    visibility: str
    probability: float | None = None
    detection_ids: tuple[int, ...] = ()

    def to_record(self, slot_id):
        return {
            "slot_id": slot_id,
            "state": self.state,
            "unknown_reason": self.unknown_reason,
            "confidence": None,
            "p_occupied": self.probability,
            "detector_D": "occupied" if self.detection_ids else "unknown",
            "detection_ids": list(self.detection_ids),
            "visibility": self.visibility,
        }


@dataclass(frozen=True, slots=True)
class EvaluatedFrame:
    setup: ObservationSetup
    request: ObservationRequest
    status: str
    detail: str | None
    models: dict | None
    slots: Mapping[ParkingSlotId, SlotEvaluation]
    detections: tuple[VehicleDetection, ...]
    image_size: tuple[int, int] | None

    def observation_for(self, key: StreamKey, row: SlotEvaluation) -> SlotObservation:
        request = self.request
        return SlotObservation(
            key=key,
            sequence=request.sequence,
            captured_at=request.captured_at,
            evaluated_at=request.evaluated_at,
            state=row.state,
            unknown_reason=row.unknown_reason,
            source_id=f"{request.session_id}/{request.sequence}",
            image_sha256=request.image_sha256,
            view_confirmed=request.view_confirmed,
            frame_status=self.status,
            visibility=row.visibility,
        )

    def to_document(self):
        """Serialize the existing schema v1 for journals and offline replay."""
        setup, request = self.setup, self.request
        configuration = setup.configuration
        width, height = self.image_size or (None, None)
        return {
            "schema_version": 1,
            "kind": "experimental_offline_occupancy",
            "parking_id": configuration.parking.id,
            "configuration_revision": configuration.revision,
            "configuration_sha256": setup.configuration_sha256,
            "camera_id": setup.camera_id,
            "source_session": request.session_id,
            "sequence": request.sequence,
            "captured_at": (
                request.captured_at.isoformat() if request.captured_at else None
            ),
            "evaluated_at": request.evaluated_at.isoformat(),
            "evaluation_clock": request.evaluation_clock,
            "max_age_seconds": request.max_age_seconds,
            "view_confirmed": request.view_confirmed,
            "image": {
                "path": request.image_source,
                "sha256": request.image_sha256,
                "width": width,
                "height": height,
            },
            "status": self.status,
            "error_detail": self.detail,
            "provenance": {
                "baseline_id": BASELINE_ID,
                "models": self.models,
                "selected_model": request.model,
            },
            "observations": [
                row.to_record(slot_id) for slot_id, row in self.slots.items()
            ],
            "detections": [detection.to_record() for detection in self.detections],
        }


def evaluate_frame(
    setup, request, image, model_provider, *, failure=(None, None), timings=None
) -> EvaluatedFrame:
    """Classify decoded pixels and qualify all ROI results as one observation."""
    configuration = setup.configuration
    projections = setup.projections
    width, height = configuration.camera_image_sizes[setup.camera_id]
    unreadable = request.unreadable_slot_ids
    reason, detail = failure
    if reason is None:
        reason = input_reason(
            image,
            setup.camera_id,
            configuration,
            request.captured_at,
            request.evaluated_at,
            request.max_age_seconds,
            request.view_confirmed,
        )
    provenance = None
    detections = ()
    observations = {
        projection.parking_slot_id: SlotEvaluation(
            "unknown",
            reason,
            (
                "operator_unreadable"
                if projection.parking_slot_id in unreadable
                else "unassessed"
            ),
        )
        for projection in projections
    }
    if reason is None:
        frame = Frame(
            camera_id=str(setup.camera_id),
            sequence=request.sequence,
            captured_at=request.captured_at,
            image=image,
        )
        try:
            models = model_provider()
            provenance = models.provenance
            inference = predict_frame(models, frame, projections, timings=timings)
            assignments = assign_vehicles(
                projections, width, height, inference.detections
            )
            inferred = {}
            for slot_id, entry in observations.items():
                probability = inference.probabilities[slot_id]
                ids = assignments[slot_id]
                state, unknown_reason = classify(probability, ids)
                if slot_id in unreadable:
                    state, unknown_reason = "unknown", "occluded"
                inferred[slot_id] = SlotEvaluation(
                    state, unknown_reason, entry.visibility, probability, tuple(ids)
                )
            observations = inferred
            detections = inference.detections
        except (OSError, ValueError, RuntimeError, ImportError, cv2.error) as error:
            reason, detail = "inference_error", str(error)
            observations = {
                slot_id: replace(entry, unknown_reason=reason)
                for slot_id, entry in observations.items()
            }
    return EvaluatedFrame(
        setup,
        request,
        reason or "observed",
        detail,
        provenance,
        observations,
        detections,
        (int(image.shape[1]), int(image.shape[0])) if image is not None else None,
    )


def observe_pixels(setup, request, image, model_provider, **kwargs):
    """Compatibility API for offline consumers of the schema v1 observation."""
    return evaluate_frame(setup, request, image, model_provider, **kwargs).to_document()


def observe(args, models_factory=None):
    selected_model = getattr(args, "model", "acpds-rcnn")
    if selected_model not in MODEL_CHOICES:
        raise ValueError(f"Unknown occupancy model: {selected_model}")
    setup = ObservationSetup.read(args.configuration, args.camera_id)
    if not args.session_id.strip():
        raise ValueError("Session ID must be nonempty")
    unreadable = frozenset(args.unreadable_slot_id)
    if not unreadable <= {p.parking_slot_id for p in setup.projections}:
        raise ValueError("Unreadable slot IDs must belong to the selected camera")
    evaluated_at = args.evaluated_at or datetime.now(timezone.utc)
    raw = None
    image = None
    reason = None
    detail = None
    try:
        raw = args.image.read_bytes()
        if raw:
            image = cv2.imdecode(
                np.frombuffer(raw, np.uint8),
                cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION,
            )
    except FileNotFoundError:
        reason = "missing_frame"
    except OSError as error:
        reason, detail = "invalid_frame", str(error)
    except cv2.error as error:
        reason, detail = "invalid_frame", str(error)
    request = ObservationRequest(
        session_id=args.session_id,
        sequence=args.sequence,
        captured_at=args.captured_at,
        evaluated_at=evaluated_at,
        max_age_seconds=args.max_age_seconds,
        view_confirmed=args.view_confirmed,
        model=selected_model,
        image_source=str(args.image.resolve()),
        image_sha256=sha256(raw).hexdigest() if raw is not None else None,
        unreadable_slot_ids=unreadable,
        evaluation_clock="provided" if args.evaluated_at else "system_utc",
    )

    def get_models():
        if models_factory is not None:
            return models_factory(args.assets, device=args.device)
        return load_models(args.assets, device=args.device, model=selected_model)

    return observe_pixels(setup, request, image, get_models, failure=(reason, detail))


def save_result(path, result):
    """Publish a complete JSON exclusively, without replacing existing files."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            mode="w",
            encoding="utf-8",
            delete=False,
        ) as stream:
            temporary = stream.name
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        # Linking is exclusive even when another writer creates path concurrently.
        os.link(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            os.unlink(temporary)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", type=Path, required=True)
    parser.add_argument("--camera-id", type=CameraId, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--captured-at", type=timestamp)
    parser.add_argument("--evaluated-at", type=timestamp)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--sequence", type=sequence_number, default=0)
    parser.add_argument("--max-age-seconds", type=positive_seconds, required=True)
    parser.add_argument("--view-confirmed", action="store_true")
    parser.add_argument("--unreadable-slot-id", action="append", default=[])
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--model", choices=MODEL_CHOICES, default="acpds-rcnn")
    parser.add_argument("--device", choices=("cpu", "cuda", "auto"), default="cpu")
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError(f"Output already exists: {args.output}")
        result = observe(args)
        save_result(args.output, result)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Cannot observe frame: {error}\n")
    print(f"Saved {len(result['observations'])} observations to {args.output}")
    if result["status"] == "inference_error":
        parser.exit(1, f"Inference failed: {result['error_detail']}\n")


if __name__ == "__main__":
    main()
