"""Shared ConvNeXt ROI4 recipe, transforms and model construction."""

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
    height, width = image.shape[:2]
    xy = np.asarray(points, dtype=np.float32)
    left, top = np.floor(xy.min(axis=0)).astype(int)
    right, bottom = np.ceil(xy.max(axis=0)).astype(int) + 1
    margin = int(np.ceil(max(right - left, bottom - top) * context))
    left, top = max(0, left - margin), max(0, top - margin)
    right, bottom = min(width, right + margin), min(height, bottom + margin)
    if right <= left or bottom <= top:
        raise ValueError("Empty crop")
    rgb = image[top:bottom, left:right]
    mask = np.zeros(rgb.shape[:2], dtype=np.uint8)
    cv2.fillPoly(mask, [np.rint(xy - [left, top]).astype(np.int32)], 255)
    scale = size / max(rgb.shape[:2])
    w, h = max(1, round(rgb.shape[1] * scale)), max(1, round(rgb.shape[0] * scale))
    rgb = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)
    mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST)
    encoded = np.zeros((size, size, 4), dtype=np.uint8)
    encoded[:, :, :3] = [124, 116, 104]  # approximate ImageNet mean padding
    x, y = (size - w) // 2, (size - h) // 2
    encoded[y : y + h, x : x + w, :3] = rgb
    encoded[y : y + h, x : x + w, 3] = mask
    return encoded, [int(v) for v in (left, top, right, bottom)]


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
