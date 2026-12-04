"""Vectorized peak selection must preserve scalar ambiguity and boundary vetoes."""

from math import sqrt

import cv2
import numpy as np
import pytest

from parkvision.detection.frame_registration import (
    _quadratic_peak_offset,
    _select_patch_peaks,
)


@pytest.mark.parametrize("radius", [6, 8, 12])
def test_peak_veto_preserves_scalar_decisions_and_positions(radius):
    rng = np.random.default_rng(20261204)
    count, side = 1000, 2 * radius + 1
    scores = rng.uniform(-1, 1, (count, side, side)).astype(np.float32)
    contrasts = rng.uniform(2, 100, count).astype(np.float32)
    scores[:5] = 0
    scores[0, 0, 0] = 1  # Unsupported boundary maximum.
    scores[1, radius, radius] = np.float32(0.85)
    scores[2, radius, radius] = np.nextafter(np.float32(0.85), np.float32(0))
    scores[3, radius, radius] = scores[3, radius, radius + 3] = 1
    scores[4] = 1  # Flat/periodic maximum.
    contrasts[1] = 3
    contrasts[2] = np.nextafter(np.float32(3), np.float32(0))
    centers = rng.uniform(20, 200, (count, 2))
    indices = np.arange(count)
    grid = np.arange(side)
    kept, positions, integers = [], [], []
    for i, score in enumerate(scores):
        if contrasts[i] < 3:
            continue
        _, peak, _, (x, y) = cv2.minMaxLoc(score)
        if peak < 0.85 or not (0 < x < 2 * radius and 0 < y < 2 * radius):
            continue
        far = (grid - x) ** 2 + (grid[:, None] - y) ** 2 >= 4
        competing = max(0.0, float(score[far].max()))
        best = sqrt(max(0, 1 - peak**2))
        other = sqrt(max(0, 1 - competing**2))
        offset = _quadratic_peak_offset(score, x, y)
        if offset is None or contrasts[i] * (other - best) < 1:
            continue
        integer = centers[i] + [x - radius, y - radius]
        kept.append(i)
        positions.append(integer + offset)
        integers.append(integer)
    actual = _select_patch_peaks(scores, contrasts, centers, indices, radius)
    expected = (
        np.array(kept),
        np.array(positions).reshape(-1, 2),
        np.array(integers).reshape(-1, 2),
    )
    for a, b in zip(actual, expected, strict=True):
        np.testing.assert_array_equal(a, b)
