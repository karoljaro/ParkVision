"""Large feature pools must retain local and bidirectional photometric gates."""

import cv2
import numpy as np
import pytest

from parkvision.detection.frame_registration import (
    _batch_refine_matches,
    _refine_match,
)


@pytest.mark.parametrize(
    "motion,gain,bias",
    [
        ((0, 0), 1, 0),
        ((2.5, -1.75), 0.8, 12),
        ((-1.4, 0.6), 1.1, -8),
        ((5, -4), 1, 0),
    ],
)
def test_batched_photometry_matches_scalar_gates(motion, gain, bias):
    rng = np.random.default_rng(16)
    reference = cv2.GaussianBlur(
        rng.integers(0, 256, (200, 320), np.uint8), (3, 3), 0.6
    )
    image = cv2.warpAffine(
        reference, np.float64([[1, 0, motion[0]], [0, 1, motion[1]]]), (320, 200)
    )
    image = np.clip(image.astype(float) * gain + bias, 0, 255).astype(np.float32)
    reference = reference.astype(np.float32)
    points = rng.uniform([30, 30], [280, 160], (80, 2))
    seeds = points + np.rint(motion)
    radius, limit = 8, 5.25
    grid = np.arange(2 * radius + 1)
    scalar = [
        _refine_match(reference, image, seed, point, limit, radius, grid)
        for seed, point in zip(seeds, points, strict=True)
    ]
    batched = _batch_refine_matches(
        reference, image, seeds, points, limit, radius, grid
    )
    mask = np.array([match is not None for match in scalar])
    np.testing.assert_array_equal(np.isfinite(batched).all(axis=1), mask)
    if mask.any():
        np.testing.assert_allclose(
            batched[mask],
            np.array([p for p in scalar if p is not None]),
            atol=2e-5,
            rtol=0,
        )


def test_batch_refuses_flat_periodic_border_and_local_motion():
    rng = np.random.default_rng(42)
    reference = rng.integers(0, 256, (200, 320), np.uint8).astype(np.float32)
    image = reference.copy()
    image[65:105, 65:105] = np.roll(image[65:105, 65:105], 12, axis=1)
    reference[120:180, 160:240] = image[120:180, 160:240] = 100
    points = np.float64([[4, 4], [85, 85], [200, 150], [270, 80]])
    matches = _batch_refine_matches(
        reference, image, points, points, 5.25, 8, np.arange(17)
    )
    assert np.isnan(matches[:3]).all()
    np.testing.assert_allclose(matches[3], points[3], atol=1e-4)
