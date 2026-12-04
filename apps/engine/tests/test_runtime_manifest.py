import json
from hashlib import sha256
from pathlib import Path

import pytest

from parkvision.configuration import load_configuration
from parkvision.occupancy import runtime_cli
from parkvision.spatial.model import map_from_camera, save_map


def manifest_fixture(tmp_path):
    cfgpath = Path(__file__).parents[1] / "examples/parking-setup-v1.json"
    cfg = load_configuration(cfgpath)

    def pin(path):
        return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}

    data = map_from_camera(
        cfg,
        "camera-east",
        pin(cfgpath)["sha256"],
        map_id="manifest-test",
        area_id="east",
        frame={
            "id": "pixels",
            "kind": "image",
            "units": "pixel",
            "axes": "x_right_y_down",
            "reference": "synthetic",
        },
    )
    mapfile = tmp_path / "map.json"
    save_map(data, mapfile)
    video = tmp_path / "not-decoded-in-manifest-test.mp4"
    video.write_bytes(b"pending decoder validation")
    assets = tmp_path / "assets.json"
    assets.write_text("{}")
    camera = dict(
        camera_id="camera-east",
        configuration={**pin(cfgpath), "kind": "approved"},
        source={**pin(video), "kind": "video"},
        assets=pin(assets),
        backend="acpds-rcnn",
        device="cpu",
        trust_mode="qualified",
        coverage_slot_ids=["slot-01"],
    )
    document = dict(
        schema_version=1,
        mode="offline",
        map=pin(mapfile),
        cameras=[camera],
        authorities=[
            dict(parking_id=cfg.parking.id, slot_id="slot-01", camera_id="camera-east")
        ],
    )
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(document))
    return path, document, data


def test_manifest_pins_geometry_and_supports_explicit_partial_coverage(tmp_path):
    path, document, _ = manifest_fixture(tmp_path)
    _, _, _, specs, _ = runtime_cli.read_manifest(path)
    assert [p.parking_slot_id for p in specs[0].setup.projections] == ["slot-01"]
    assert specs[0].assets_sha256 == document["cameras"][0]["assets"]["sha256"]
    document["cameras"][0]["configuration"]["sha256"] = "0" * 64
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="differs"):
        runtime_cli.read_manifest(path)


def test_manifest_rejects_duplicate_keys_and_invalid_coverage(tmp_path):
    path, document, _ = manifest_fixture(tmp_path)
    path.write_text('{"schema_version":1,"schema_version":1}')
    with pytest.raises(ValueError):
        runtime_cli.read_manifest(path)
    document["cameras"][0]["coverage_slot_ids"] = ["missing"]
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="Partial coverage"):
        runtime_cli.read_manifest(path)


def test_cli_never_reports_success_when_all_inferences_fail(tmp_path, monkeypatch):
    path, document, data = manifest_fixture(tmp_path)
    monkeypatch.setattr(
        runtime_cli, "read_manifest", lambda p: (document, data, {}, [], None)
    )

    class FailedRuntime:
        def __init__(self, *args, **kwargs):
            pass

        def stop(self):
            pass

        def run(self):
            return dict(
                cameras=[
                    dict(
                        counts=dict(
                            completed=3, successful_inferences=0, inference_errors=3
                        )
                    )
                ],
                elapsed_seconds=1.0,
            )

    monkeypatch.setattr(runtime_cli, "MultiCameraRuntime", FailedRuntime)
    monkeypatch.setattr(
        "sys.argv",
        [
            "parkvision-multi-camera",
            "--manifest",
            str(path),
            "--output-dir",
            str(tmp_path / "output"),
        ],
    )
    with pytest.raises(SystemExit) as result:
        runtime_cli.main()
    assert result.value.code == 1
    assert (tmp_path / "output/result.json").is_file()
