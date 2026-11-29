"""ConvNeXt with explicit target footprint and a typed abstaining contract."""

from dataclasses import dataclass
from math import isfinite
from typing import Literal

import numpy as np
import torch
from parkvision.occupancy.roi4 import (
    ARCHITECTURE as ARCHITECTURE,
    build_model as build_model,
    tensor_input as _tensor_input,
)
State = Literal["free", "occupied", "unknown"]


@dataclass(frozen=True, slots=True)
class SlotPrediction:
    """View-local estimate; cross-camera physical IDs need operator mapping."""

    slot_projection_id: str
    state: State
    occupied_score: float
    reason: str | None


def decide(
    slot_projection_id: str,
    score: float,
    *,
    view_confirmed=False,
    visibility: Literal["visible", "occluded", "unassessed"] = "unassessed",
    legal_slot=False,
    free_max=0.10,
    occupied_min=0.90
) -> SlotPrediction:
    if not slot_projection_id.strip():
        raise ValueError("Missing target slot")
    if not isfinite(score) or not 0 <= score <= 1:
        raise ValueError("Invalid occupied score")
    if not 0 <= free_max < occupied_min <= 1:
        raise ValueError("Overlapping decision thresholds")
    if visibility not in {"visible", "occluded", "unassessed"}:
        raise ValueError("Invalid visibility")
    reason = None
    state: State = "unknown"
    if not legal_slot:
        reason = "not_confirmed_parking_slot"
    elif not view_confirmed:
        reason = "view_unconfirmed"
    elif visibility != "visible":
        reason = "visibility_" + visibility
    elif score <= free_max:
        state = "free"
    elif score >= occupied_min:
        state = "occupied"
    else:
        reason = "score_abstention"
    return SlotPrediction(slot_projection_id, state, score, reason)


def _augment(tensor):
    # Joint geometry; RGB-only illumination changes. Never random-crop ROI.
    if torch.rand(()) < 0.5:
        tensor = tensor.flip(2)
    gain = 0.80 + 0.40 * torch.rand(())
    offset = -0.06 + 0.12 * torch.rand(())
    tensor[:3] = (tensor[:3] * gain + offset).clamp(0, 1)
    return tensor


def tensor_input(array: np.ndarray, augment=False) -> torch.Tensor:
    return _tensor_input(array, transform=_augment if augment else None)
