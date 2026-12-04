"""Prepare and inspect parking geometry for the existing LabelMe approval workflow."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import cv2

from .capture.frame import Frame
from .configuration import load_configuration
from .configuration_preview import render_configuration_preview
from .detection.opencv_slot_detector import OpenCVSlotDetector
from .domain.types import CameraId, ParkingId
from .geometry_sequence_setup import propose_sequence
from .geometry_setup_export import (
    _export_geometry,
    _json_bytes,
    _png_bytes,
    _polygon_pixels,
    _read_reference,
    _save_review,
)


def propose_geometry(
    image_path: Path,
    output_dir: Path,
    *,
    parking_id: ParkingId,
    parking_name: str,
    camera_id: CameraId,
    camera_name: str,
    revision: int = 1,
    corridors_path: Path | None = None,
) -> tuple[int, int]:
    """Export an editable draft, diagnostic evidence, and a visual comparison."""
    reference = _read_reference(image_path)
    frame = Frame(camera_id, 0, datetime.now(UTC), reference.image)
    corridors = ()
    if corridors_path is not None:
        from .detection.row_corridor import RowCorridor

        document = json.loads(corridors_path.read_bytes())
        if document.get("schema_version") != 1:
            raise ValueError("Unsupported row-corridor schema")
        corridors = tuple(RowCorridor(**row) for row in document["corridors"])
    result = OpenCVSlotDetector().analyze(frame, corridors=corridors)
    return _export_geometry(
        reference,
        result,
        output_dir,
        parking_id=parking_id,
        parking_name=parking_name,
        camera_id=camera_id,
        camera_name=camera_name,
        revision=revision,
    )


def export_verified_review(
    image_path: Path,
    configuration_path: Path,
    output_dir: Path,
    *,
    camera_id: CameraId | None = None,
) -> int:
    """Show operator-verified projections from an approved configuration revision."""
    configuration = load_configuration(configuration_path)
    if camera_id is None:
        if len(configuration.cameras) != 1:
            raise ValueError(
                "Select --camera-id for a configuration with several cameras"
            )
        camera_id = configuration.cameras[0].id
    reference = _read_reference(image_path)
    projections = configuration.projections_for_camera(
        camera_id, image_width=reference.width, image_height=reference.height
    )
    assert configuration.approved_at is not None  # Guaranteed by load_configuration.
    verified = {
        "schema_version": 1,
        "coordinate_space": "reference_image_pixel_centers",
        "parking_id": configuration.parking.id,
        "camera_id": camera_id,
        "revision": configuration.revision,
        "approved_by": configuration.approved_by,
        "approved_at": configuration.approved_at.isoformat(),
        "preview_image_sha256": reference.digest,
        "image_width": reference.width,
        "image_height": reference.height,
        "projections": [
            {
                "slot_id": projection.parking_slot_id,
                "status": "operator_verified",
                "polygon": _polygon_pixels(projection.polygon, reference),
            }
            for projection in projections
        ],
    }
    preview = render_configuration_preview(configuration, camera_id, reference.image)
    _save_review(
        output_dir,
        {"verified.json": _json_bytes(verified), "preview.png": _png_bytes(preview)},
    )
    return len(projections)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    propose = commands.add_parser(
        "propose", help="Detect geometry and write a LabelMe draft"
    )
    verified = commands.add_parser("verified", help="Preview an approved configuration")
    sequence = commands.add_parser(
        "propose-sequence",
        help="Fuse a declared same-camera sequence into a LabelMe draft",
    )
    for command in (propose, verified):
        command.add_argument("--image", type=Path, required=True)
        command.add_argument("--output-dir", type=Path, required=True)
    sequence.add_argument("--manifest", type=Path, required=True)
    sequence.add_argument("--output-dir", type=Path, required=True)
    for command in (propose, sequence):
        command.add_argument("--parking-id", type=ParkingId, required=True)
        command.add_argument("--parking-name", required=True)
        command.add_argument("--camera-id", type=CameraId, required=True)
        command.add_argument("--camera-name", required=True)
        command.add_argument("--revision", type=int, default=1)
    propose.add_argument(
        "--row-corridors",
        type=Path,
        help="Pinned physical rear/entrance boundaries for operator-assisted proposals",
    )
    verified.add_argument("--camera-id", type=CameraId)
    verified.add_argument("--configuration", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command in ("propose", "propose-sequence"):
            if args.command == "propose-sequence":
                propose_function = propose_sequence
                input_path = args.manifest
            else:
                propose_function = propose_geometry
                input_path = args.image
            found, unresolved = propose_function(
                input_path,
                args.output_dir,
                parking_id=args.parking_id,
                parking_name=args.parking_name,
                camera_id=args.camera_id,
                camera_name=args.camera_name,
                revision=args.revision,
                **(
                    {"corridors_path": args.row_corridors}
                    if args.command == "propose"
                    else {}
                ),
            )
            print(
                f"DRAFT: {found} proposed polygons, {unresolved} unresolved candidates"
            )
            evidence = json.loads((args.output_dir / "evidence.json").read_bytes())
            summary = evidence["summary"]
            print(
                f"PARTIAL: {summary['partial_hypotheses']} marking hypotheses, "
                f"{summary['open_rows']} open row structures"
            )
            print(
                f"REJECTED: {summary['rejected_partial_hypotheses']} "
                "non-parking partial hypotheses"
            )
            print(f"Open in LabelMe with --nodata: {args.output_dir / 'draft.json'}")
        else:
            count = export_verified_review(
                args.image,
                args.configuration,
                args.output_dir,
                camera_id=args.camera_id,
            )
            print(f"Read {count} operator_verified projections")
    except (ValueError, OSError, cv2.error) as error:
        parser.exit(2, f"Cannot prepare geometry review: {error}\n")


if __name__ == "__main__":
    main()
