"""Run pinned video sources or configured RTSP streams on one spatial map."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import signal
import os

from ..capture.camera_integrity import CameraIntegrityReference
from ..capture.occupancy_output import LiveOutput
from ..capture.occupancy_source import RTSPSource, VideoFileSource
from ..configuration import _unique_object
from ..demonstration import _file_identity, _pinned_video_identity
from ..labelme_configuration import load_labelme_configuration
from ..spatial.model import load_map, save_map
from ..spatial.preview import runtime_svg
from .assets import file_hash
from .geometry import CameraGeometry
from .live import utc_now
from .observe import ObservationSetup
from .runtime import CameraSpec, MultiCameraRuntime, SourceClock


class PinnedVideoSource:
    """Verify identity before decoding and at each frame boundary."""

    def __init__(self, path, digest, camera, sample_hz):
        self.path = path
        self.identity = _pinned_video_identity(path, digest, lambda: None)
        self.source = VideoFileSource(
            path,
            camera,
            datetime(2000, 1, 1, tzinfo=timezone.utc),
            sample_hz=sample_hz,
            sampling="pts_grid",
            validate_skipped_frames=False,
        )

    def __iter__(self):
        for event in self.source:
            if _file_identity(self.path.stat()) != self.identity:
                raise ValueError("Pinned video changed during decoding")
            yield event

    def close(self):
        self.source.close()


def read_manifest(path):
    """Read exact pins, without approving geometry or deriving source clocks."""
    raw = path.read_bytes()
    document = json.loads(raw, object_pairs_hook=_unique_object)
    if (
        type(document.get("schema_version")) is not int
        or document.get("schema_version") != 1
        or document.get("mode")
        not in {
            "offline",
            "paced",
            "rtsp",
        }
    ):
        raise ValueError("Unsupported runtime manifest")
    base = path.parent

    def pinned(record):
        target = (base / record["path"]).resolve()
        if file_hash(target) != record["sha256"]:
            raise ValueError(f"Input differs from manifest: {target.name}")
        return target

    spatial_map = load_map(pinned(document["map"]))
    origin = (
        datetime(2000, 1, 1, tzinfo=timezone.utc)
        if document["mode"] == "offline"
        else utc_now()
    )
    specs = []
    for camera in document["cameras"]:
        cfg = camera["configuration"]
        config_path = pinned(cfg)
        if cfg["kind"] == "labelme":
            reference = pinned(camera["reference"])
            configuration = load_labelme_configuration(
                config_path, reference, reviewed_annotation_sha256=cfg["sha256"]
            )
            camera_id = camera["camera_id"]
            setup = ObservationSetup(
                configuration,
                cfg["sha256"],
                camera_id,
                CameraGeometry.from_configuration(
                    configuration, camera_id, cfg["sha256"]
                ),
            )
        elif cfg["kind"] == "approved":
            setup = ObservationSetup.read(config_path, camera["camera_id"])
        else:
            raise ValueError("Unsupported configuration kind")
        if file_hash(config_path) != cfg["sha256"]:
            raise ValueError("Configuration changed during reading")
        if "coverage_slot_ids" in camera:
            from dataclasses import replace

            selected = camera["coverage_slot_ids"]
            known = {p.parking_slot_id for p in setup.projections}
            if (
                not selected
                or len(set(selected)) != len(selected)
                or not set(selected) <= known
            ):
                raise ValueError(
                    "Partial coverage must select existing unique camera projections"
                )
            setup = replace(
                setup,
                projections=tuple(
                    p for p in setup.projections if p.parking_slot_id in selected
                ),
            )
        rate = camera.get("sample_hz", 1.0)
        source_config = camera["source"]
        if source_config["kind"] == "video" and document["mode"] != "rtsp":
            source = PinnedVideoSource(
                pinned(source_config), source_config["sha256"], setup.camera_id, rate
            )
            mapping = SourceClock(
                origin,
                source_config.get("origin_pts", 0.0),
                source_config.get("offset_seconds", 0.0),
            )
        elif source_config["kind"] == "rtsp" and document["mode"] == "rtsp":
            source = RTSPSource(source_config["url"], setup.camera_id, sample_hz=rate)
            mapping = SourceClock(origin, kind="host_utc")
        else:
            raise ValueError("Source kind and runtime mode disagree")
        integrity = None
        if camera.get("integrity_reference") is not None:
            integrity = CameraIntegrityReference.load(
                pinned(camera["integrity_reference"]),
                setup.configuration,
                setup.configuration_sha256,
                setup.camera_id,
            )
        specs.append(
            CameraSpec(
                setup,
                source,
                pinned(camera["assets"]),
                camera["backend"],
                camera["device"],
                mapping,
                trust_mode=camera["trust_mode"],
                integrity_reference=integrity,
                diagnostic_slot_ids=tuple(camera.get("diagnostic_slot_ids", ())),
                source_id=source_config.get("sha256", "configured-rtsp-source"),
                precision=camera.get("precision", "fp32"),
                profile=camera.get("profile", False),
                assets_sha256=camera["assets"]["sha256"],
            )
        )
    authorities = {
        (r["parking_id"], r["slot_id"]): r["camera_id"] for r in document["authorities"]
    }
    if len(authorities) != len(document["authorities"]):
        raise ValueError("Duplicate physical-slot authority")
    if path.read_bytes() != raw:
        raise ValueError("Runtime manifest changed during reading")
    graph = None
    if document.get("graph") is not None:
        graph = json.loads(
            pinned(document["graph"]).read_bytes(), object_pairs_hook=_unique_object
        )
    return document, spatial_map, authorities, specs, graph


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        document, spatial_map, authorities, specs, graph = read_manifest(args.manifest)
        args.output_dir.mkdir(parents=True, exist_ok=False)
        with LiveOutput(args.output_dir) as output:
            save_map(spatial_map, args.output_dir / "map.json")

            class SpatialOutput:
                def publish(self, event, snapshot):
                    output.publish(event, snapshot)
                    temporary = args.output_dir / ".map-live.svg.tmp"
                    temporary.write_text(runtime_svg(spatial_map, snapshot, graph))
                    os.replace(temporary, args.output_dir / "map-live.svg")

            runtime = MultiCameraRuntime(
                spatial_map,
                authorities,
                specs,
                SpatialOutput(),
                mode=document["mode"],
                graph=graph,
                route_start=document.get("route_start"),
                demonstration_routing=document.get("demonstration_routing", False),
                share_models=document.get("share_models", True),
            )
            previous = {
                sig: signal.signal(sig, lambda *_: runtime.stop())
                for sig in (signal.SIGINT, signal.SIGTERM)
            }
            try:
                result = runtime.run()
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
        (args.output_dir / "result.json").write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n"
        )
        print(
            json.dumps(
                {
                    "cameras": result["cameras"],
                    "elapsed_seconds": result["elapsed_seconds"],
                }
            )
        )
        if not any(c["counts"]["successful_inferences"] for c in result["cameras"]):
            parser.exit(1, "No camera produced a usable observation\n")
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        parser.exit(1, f"Multi-camera runtime failed: {error}\n")


if __name__ == "__main__":
    main()
