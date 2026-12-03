"""Shared ConvNeXt ROI4 recipe, transforms and model construction."""

from dataclasses import dataclass, field
from functools import lru_cache

import cv2
import numpy as np

from .assets import file_hash

RECIPE = {"size": 224, "context": 0.25, "format": "RGB+ROI-mask-letterbox-v1"}
ARCHITECTURE = "convnext_tiny_imagenet1k_v1_rgb_roi4"


def encode_slot(
    image: np.ndarray, points: list, size=RECIPE["size"], context=RECIPE["context"]
):
    """RGB uint8 and target mask share one crop/letterbox without cutting ROI.

    Input image is RGB. The mask marks the ground footprint; the surrounding
    context remains visible (including the elevated body of a parked vehicle).
    """
    plan = prepare_slot(image.shape[:2], points, size=size, context=context)
    return plan.encode(image), list(plan.crop)


@dataclass(frozen=True, slots=True)
class SlotEncoding:
    image_shape: tuple[int, int]
    crop: tuple[int, int, int, int]
    resized: tuple[int, int]
    offset: tuple[int, int]
    template: np.ndarray = field(repr=False, compare=False)

    def encode(self, image):
        if image.shape[:2] != self.image_shape:
            raise ValueError("ROI plan image dimensions differ")
        left, top, right, bottom = self.crop
        w, h = self.resized
        x, y = self.offset
        encoded = self.template.copy()
        encoded[y : y + h, x : x + w, :3] = cv2.resize(
            image[top:bottom, left:right], (w, h), interpolation=cv2.INTER_AREA
        )
        return encoded


def prepare_slot(image_shape, points, size=RECIPE["size"], context=RECIPE["context"]):
    """Prepare crop and mask once; RGB resampling keeps the frozen v1 recipe."""
    height, width = image_shape
    xy = np.asarray(points, dtype=np.float32)
    left, top = np.floor(xy.min(axis=0)).astype(int)
    right, bottom = np.ceil(xy.max(axis=0)).astype(int) + 1
    margin = int(np.ceil(max(right - left, bottom - top) * context))
    left, top = max(0, left - margin), max(0, top - margin)
    right, bottom = min(width, right + margin), min(height, bottom + margin)
    if right <= left or bottom <= top:
        raise ValueError("Empty crop")
    mask = np.zeros((bottom - top, right - left), dtype=np.uint8)
    cv2.fillPoly(mask, [np.rint(xy - [left, top]).astype(np.int32)], 255)
    scale = size / max(mask.shape)
    w, h = max(1, round(mask.shape[1] * scale)), max(1, round(mask.shape[0] * scale))
    mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST)
    encoded = np.zeros((size, size, 4), dtype=np.uint8)
    encoded[:, :, :3] = [124, 116, 104]  # approximate ImageNet mean padding
    x, y = (size - w) // 2, (size - h) // 2
    encoded[y : y + h, x : x + w, 3] = mask
    encoded.setflags(write=False)
    return SlotEncoding(
        (height, width),
        tuple(int(v) for v in (left, top, right, bottom)),
        (w, h),
        (x, y),
        encoded,
    )


@lru_cache(maxsize=128)
def cached_slot_encoding(
    identity, image_shape, points, size, context, recipe_format=RECIPE["format"]
):
    """Bounded CPU-only cache; identity includes camera/config/revision/geometry."""
    return prepare_slot(image_shape, points, size=size, context=context)


def build_model(pretrained=None, expected_sha256=None):
    import torch
    from torch import nn
    from torchvision.models import convnext_tiny

    model = convnext_tiny(weights=None)
    if pretrained is not None:
        if not expected_sha256 or file_hash(pretrained) != expected_sha256:
            raise ValueError("Pretrained checkpoint hash mismatch")
        state = torch.load(pretrained, map_location="cpu", weights_only=True)
        model.load_state_dict(state)
    old = model.features[0][0]
    stem = nn.Conv2d(4, old.out_channels, old.kernel_size, old.stride, old.padding)
    with torch.no_grad():
        stem.weight[:, :3].copy_(old.weight)
        stem.weight[:, 3:].zero_()
        stem.bias.copy_(old.bias)
    model.features[0][0] = stem
    model.classifier[-1] = nn.Linear(model.classifier[-1].in_features, 2)
    return model


def tensor_input(array: np.ndarray, *, transform=None):
    import torch

    size = RECIPE["size"]
    if array.shape != (size, size, 4) or array.dtype != np.uint8:
        raise ValueError("Expected uint8 RGB+ROI array")
    tensor = torch.from_numpy(array.copy()).permute(2, 0, 1).float() / 255
    if transform is not None:
        tensor = transform(tensor)
    mean = torch.tensor((0.485, 0.456, 0.406))[:, None, None]
    std = torch.tensor((0.229, 0.224, 0.225))[:, None, None]
    tensor[:3] = (tensor[:3] - mean) / std
    return tensor


def tensor_batch(arrays):
    """Apply the same elementwise inference recipe in one CPU batch."""
    import torch

    size = RECIPE["size"]
    if not arrays or any(
        a.shape != (size, size, 4) or a.dtype != np.uint8 for a in arrays
    ):
        raise ValueError("Expected uint8 RGB+ROI arrays")
    batch = torch.from_numpy(np.stack(arrays)).permute(0, 3, 1, 2).float() / 255
    mean = torch.tensor((0.485, 0.456, 0.406))[None, :, None, None]
    std = torch.tensor((0.229, 0.224, 0.225))[None, :, None, None]
    batch[:, :3] = (batch[:, :3] - mean) / std
    return batch.contiguous()
