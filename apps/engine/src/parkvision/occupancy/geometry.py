"""Immutable per-camera geometry, separate from models and temporal state."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

import cv2
import numpy as np

from ..domain.slot_projection import SlotProjection


@dataclass(frozen=True, slots=True)
class CameraGeometry(Sequence):
    parking_id: str
    camera_id: str
    revision: int
    configuration_sha256: str
    image_size: tuple[int, int]
    projections: tuple[SlotProjection, ...]
    pixels: object = field(init=False, repr=False, compare=False)
    areas: object = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "projections", tuple(self.projections))
        object.__setattr__(self, "image_size", tuple(self.image_size))
        width, height = self.image_size
        if (
            type(self.revision) is not int
            or self.revision < 1
            or any(type(v) is not int or v < 2 for v in (width, height))
            or not self.projections
            or any(p.camera_id != self.camera_id for p in self.projections)
            or len({p.parking_slot_id for p in self.projections})
            != len(self.projections)
        ):
            raise ValueError("Invalid camera geometry identity")
        pixels = {}
        for projection in self.projections:
            polygon = np.array(
                [(v.x, v.y) for v in projection.polygon.vertices], dtype=np.float32
            ) * np.float32((width - 1, height - 1))
            polygon.setflags(write=False)
            pixels[projection.parking_slot_id] = polygon
        object.__setattr__(self, "pixels", MappingProxyType(pixels))
        object.__setattr__(
            self,
            "areas",
            MappingProxyType({k: cv2.contourArea(p) for k, p in pixels.items()}),
        )

    @classmethod
    def from_configuration(cls, configuration, camera_id, configuration_sha256):
        width, height = configuration.camera_image_sizes[camera_id]
        return cls(
            configuration.parking.id,
            camera_id,
            configuration.revision,
            configuration_sha256,
            (width, height),
            configuration.projections_for_camera(
                camera_id, image_width=width, image_height=height
            ),
        )

    @property
    def identity(self):
        # Include contents as well as operator-controlled revision metadata.
        return (
            self.parking_id,
            self.camera_id,
            self.revision,
            self.configuration_sha256,
            self.image_size,
            self.projections,
        )

    def __len__(self):
        return len(self.projections)

    def __getitem__(self, index):
        return self.projections[index]

    def validate_frame(self, frame):
        if (
            frame.camera_id != self.camera_id
            or tuple(frame.image.shape[1::-1]) != self.image_size
        ):
            raise ValueError("Frame camera/dimensions differ from cached geometry")
