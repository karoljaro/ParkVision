from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from parkvision.configuration import load_configuration
from parkvision.detection.occupancy_rules import (
    projection_polygons,
    assess_demonstration,
)
from parkvision.occupancy.geometry import CameraGeometry
from parkvision.occupancy.roi4 import cached_slot_encoding, prepare_slot


def test_pixel_cache_is_read_only_scoped_and_rule_equivalent():
    configuration = load_configuration(
        Path(__file__).parents[1] / "examples/parking-setup-v1.json"
    )
    geometry = CameraGeometry.from_configuration(configuration, "camera-east", "a" * 64)
    polygons = projection_polygons(geometry, 1280, 720)
    with pytest.raises(ValueError, match="camera/dimensions"):
        geometry.validate_frame(
            SimpleNamespace(camera_id="other", image=np.zeros((720, 1280, 3), np.uint8))
        )
    assert polygons is projection_polygons(geometry, 1280, 720)
    with pytest.raises(ValueError):
        polygons["slot-01"][0, 0] = 100
    with pytest.raises(ValueError, match="dimensions"):
        projection_polygons(geometry, 640, 360)
    detections = [{"bbox": [0, 0, 600, 600], "score": 0.9, "category": "bus"}]
    assert assess_demonstration(
        geometry, 1280, 720, [0.0, 1.0], detections
    ) == assess_demonstration(tuple(geometry), 1280, 720, [0.0, 1.0], detections)
    assert replace(geometry, revision=2).identity != geometry.identity
    assert (
        replace(geometry, configuration_sha256="b" * 64).identity != geometry.identity
    )
    assert (
        CameraGeometry.from_configuration(
            configuration, "camera-west", "a" * 64
        ).identity
        != geometry.identity
    )


def test_roi_cache_invalidates_context_resolution_and_geometry():
    points = ((10, 10), (40, 10), (40, 70), (10, 70))
    first = cached_slot_encoding(("camera", 1), (80, 120), points, 224, 0.25)
    assert first is cached_slot_encoding(("camera", 1), (80, 120), points, 224, 0.25)
    assert first is not cached_slot_encoding(
        ("camera", 2), (80, 120), points, 224, 0.25
    )
    assert first is not cached_slot_encoding(
        ("camera", 1), (160, 240), points, 224, 0.25
    )
    assert first is not cached_slot_encoding(
        ("other-camera", 1), (80, 120), points, 224, 0.25
    )
    with pytest.raises(ValueError, match="dimensions"):
        first.encode(np.zeros((40, 60, 3), np.uint8))
    assert cached_slot_encoding.cache_info().maxsize == 128


def test_plan_output_does_not_mutate_shared_mask():
    plan = prepare_slot((80, 120), [(0, 0), (119, 0), (60, 79)])
    image = np.full((80, 120, 3), 255, np.uint8)
    first = plan.encode(image)
    first.fill(0)
    second = plan.encode(image)
    assert second.max() == 255 and np.any(second[:, :, 3])
    assert not plan.template.flags.writeable
