"""Export existing camera geometry as a versioned spatial-map proposal."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np

from ..configuration import _record, _unique_object, load_configuration
from ..labelme_configuration import load_labelme_configuration
from .model import map_from_camera, save_map
from .preview import comparison_image, map_svg
from .transform import GroundTransform


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--configuration", type=Path)
    source.add_argument("--annotation", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--camera-id")
    parser.add_argument("--control-points", type=Path)
    parser.add_argument("--map-id", required=True)
    parser.add_argument("--area-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.annotation:
            if args.reference is None:
                raise ValueError("LabelMe import requires --reference")
            config_bytes = args.annotation.read_bytes()
            configuration = load_labelme_configuration(
                args.annotation,
                args.reference,
                reviewed_annotation_sha256=sha256(config_bytes).hexdigest(),
            )
            camera_id = args.camera_id or configuration.cameras[0].id
            if args.annotation.read_bytes() != config_bytes:
                raise ValueError("Annotation changed during reading")
            config_hash = sha256(config_bytes).hexdigest()
        else:
            config_bytes = args.configuration.read_bytes()
            configuration = load_configuration(args.configuration)
            if args.configuration.read_bytes() != config_bytes:
                raise ValueError("Configuration changed during reading")
            config_hash = sha256(config_bytes).hexdigest()
            camera_id = args.camera_id
        if camera_id not in configuration.camera_image_sizes:
            raise ValueError("Select a configured --camera-id")
        transform = None
        frame = {
            "id": f"image-{camera_id}",
            "kind": "image",
            "units": "pixel",
            "axes": "x_right_y_down",
            "reference": config_hash,
        }
        control_hash = None
        if args.control_points:
            raw = args.control_points.read_bytes()
            control_hash = sha256(raw).hexdigest()
            controls = _record(
                json.loads(raw, object_pairs_hook=_unique_object),
                "camera_id configuration_sha256 frame fit_image fit_map "
                "check_image check_map",
                "controls",
            )
            if (
                controls["camera_id"] != camera_id
                or controls["configuration_sha256"] != config_hash
            ):
                raise ValueError(
                    "Control points refer to a different camera/configuration"
                )
            frame = controls["frame"]
            transform = GroundTransform.fit(
                controls["fit_image"],
                controls["fit_map"],
                check_image=controls["check_image"],
                check_map=controls["check_map"],
            )
        data = map_from_camera(
            configuration,
            camera_id,
            config_hash,
            map_id=args.map_id,
            area_id=args.area_id,
            frame=frame,
            transform=transform,
        )
        args.output_dir.mkdir(parents=True, exist_ok=False)
        save_map(data, args.output_dir / "map.json")
        (args.output_dir / "map.svg").write_text(map_svg(data), encoding="utf-8")
        diagnostics = {
            "configuration_sha256": config_hash,
            "control_points_sha256": control_hash,
            "frame_kind": frame["kind"],
            "transform": transform.diagnostics() if transform else None,
            "extrapolated_slots": [
                f["slot_id"]
                for f in data["features"]
                if f["provenance"]["extrapolated"]
            ],
            "operator_approval_created": False,
        }
        if args.reference:
            raw = args.reference.read_bytes()
            image = cv2.imdecode(
                np.frombuffer(raw, np.uint8),
                cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION,
            )
            if image is None:
                raise ValueError("Cannot decode reference")
            diagnostics["reference_sha256"] = sha256(raw).hexdigest()
            if transform:
                comparison = comparison_image(
                    data, camera_id, image, area_id=args.area_id
                )
                if not cv2.imwrite(str(args.output_dir / "comparison.png"), comparison):
                    raise OSError("Cannot write spatial comparison")
        (args.output_dir / "diagnostics.json").write_text(
            json.dumps(diagnostics, indent=2, allow_nan=False) + "\n"
        )
        print(
            json.dumps(
                {
                    "map": str(args.output_dir / "map.json"),
                    "slots": len(data["features"]),
                    "frame_kind": frame["kind"],
                }
            )
        )
    except (OSError, ValueError, KeyError, TypeError, cv2.error) as error:
        parser.exit(1, f"Cannot export spatial map: {error}\n")


if __name__ == "__main__":
    main()
