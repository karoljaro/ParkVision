"""Optional kernels must preserve gates, source precision and worker isolation."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import pytest

from parkvision.detection import frame_registration as registration
from parkvision.detection import registration_acceleration as acceleration


@pytest.fixture
def kernels(monkeypatch, tmp_path):
    pytest.importorskip("numba")
    monkeypatch.setenv("PARKVISION_REGISTRATION_BACKEND", "numba")
    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path / "jit-cache"))
    monkeypatch.setenv("NUMBA_NUM_THREADS", "2")
    monkeypatch.setenv("NUMBA_THREADING_LAYER", "threadsafe")
    return acceleration.registration_kernels()


@pytest.mark.parametrize("size", [11, 21, 37])
def test_compiled_sampling_and_ncc_preserve_reference(kernels, monkeypatch, size):
    rng = np.random.default_rng(42)
    image = rng.uniform(0, 255, (120, 160)).astype(np.float32)
    points = rng.uniform([22, 22], [138, 98], (100, 2))
    targets = points + rng.uniform(-0.2, 0.2, points.shape)
    monkeypatch.setenv("PARKVISION_REGISTRATION_BACKEND", "reference")
    expected = registration._batch_scores(image, image, points, targets, size)
    actual = kernels.scores_parallel(image, image, points, targets, size)
    assert actual.dtype == np.float64
    np.testing.assert_allclose(actual, expected, rtol=0, atol=3e-7)
    a = kernels.patches_parallel(image, points, size)
    b = np.array(
        [cv2.getRectSubPix(image, (size, size), tuple(p)).ravel() for p in points]
    )
    np.testing.assert_allclose(a, b, rtol=0, atol=5e-5)
    # Contrast and borders remain refusals, rather than zero-score successes.
    flat = np.full_like(image, 120)
    assert np.all(kernels.scores_parallel(flat, flat, points, targets, size) == -1)
    edge = np.float64([[2, 2], [159, 119], [np.nan, 40]])
    assert np.all(kernels.scores_parallel(image, image, edge, edge, size) == -1)


def test_distinct_points_keep_order_and_physical_separation(kernels, monkeypatch):
    rng = np.random.default_rng(66)
    source = rng.uniform([0, 0], [300, 180], (2000, 2))
    source[:4] = [[12, 12], [24, 12], [np.nextafter(24.0, 0), 12], [24, 24]]
    target = source + rng.uniform(-1, 1, source.shape)
    monkeypatch.setenv("PARKVISION_REGISTRATION_BACKEND", "reference")
    expected, _ = registration._distinct_points(source, target)
    indices = kernels.distinct_indices(source, target, 12.0)
    np.testing.assert_array_equal(source[indices], expected)


def test_parallel_calls_from_independent_camera_workers(kernels):
    rng = np.random.default_rng(16)
    image = rng.uniform(0, 255, (120, 160)).astype(np.float32)
    points = rng.uniform([22, 22], [138, 98], (100, 2))

    def evaluate(_):
        return kernels.scores_parallel(image, image, points, points, 21)

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(evaluate, range(6)))
    for result in results:
        np.testing.assert_allclose(result, 1, rtol=0, atol=1e-12)


def test_warmup_covers_mixed_point_arrays_without_stream_compilation(kernels):
    image = np.full((100, 100), 120, np.float32)
    points = np.full((64, 2), 40.0, np.float32)[::2]
    names = (
        "patches_serial",
        "patches_parallel",
        "scores_parallel",
        "distinct_indices",
        "hamming_nearest",
    )
    before = {name: list(getattr(kernels, name).signatures) for name in names}
    registration._patches(image, points, 11)
    registration._patches(image, points[:3], 21)
    registration._batch_scores(image, image, points, points, 11)
    registration._distinct_points(points, points)
    descriptors = np.zeros((32, 4), np.uint64)
    kernels.hamming_nearest(
        points.astype(np.float64),
        points.astype(np.float64),
        descriptors,
        descriptors,
        np.ones(32),
        True,
    )
    after = {name: list(getattr(kernels, name).signatures) for name in names}
    assert before == after


@pytest.mark.parametrize("count,duplicates", [(1, False), (64, False), (500, True)])
def test_local_hamming_matches_opencv_in_both_directions(
    kernels, monkeypatch, count, duplicates
):
    rng = np.random.default_rng(20261204)
    source = rng.uniform(0, 400, (count, 2))
    target = source + rng.uniform(-0.2, 0.2, source.shape)
    sd = rng.integers(0, 256, (count, 32), dtype=np.uint8)
    rd = sd.copy()
    if duplicates:
        # Equal best distances must fail the ratio test, preserving tie order.
        sd[:20] = rd[:20] = sd[0]
        source[:20] = target[:20] = source[0]
    mask = np.full((400, 400), 255, np.uint8)
    image = np.zeros_like(mask)
    features = {id(mask): (source, target, sd, rd, 1.0)}
    monkeypatch.setenv("PARKVISION_REGISTRATION_BACKEND", "reference")
    expected = registration._orb_matches(image, image, mask, features=features)
    monkeypatch.setenv("PARKVISION_REGISTRATION_BACKEND", "numba")
    actual = registration._orb_matches(image, image, mask, features=features)
    np.testing.assert_array_equal(actual[0], expected[0])
    np.testing.assert_array_equal(actual[1], expected[1])


def test_hamming_radius_boundary_and_missing_second_neighbour(kernels):
    source = np.float64([[0, 0], [1, 0], [np.nextafter(1.0, 2.0), 0]])
    target = np.float64([[0, 0], [1, 0]])
    sd = np.array([[0, 0, 0, 0], [1, 0, 0, 0], [3, 0, 0, 0]], np.uint64)
    rd = sd[:2].copy()
    radii = np.array([1.0, 1.0, 0.0])
    for reverse in [False, True]:
        # Explicit distance relation, including equality and the adjacent float.
        eligibility = np.uint8(
            np.sum((source[:, None] - target[None]) ** 2, axis=2) <= radii[:, None]
        )
        matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        a, b = sd.view(np.uint8), rd.view(np.uint8)
        if reverse:
            a, b, eligibility = b, a, np.ascontiguousarray(eligibility.T)
        entries = matcher.knnMatch(a, b, k=2, mask=eligibility)
        expected = np.full(len(a), -1)
        for i, entry in enumerate(entries):
            if len(entry) == 2 and entry[0].distance < 0.75 * entry[1].distance:
                expected[i] = entry[0].trainIdx
        actual = kernels.hamming_nearest(source, target, sd, rd, radii, reverse)
        np.testing.assert_array_equal(actual, expected)


def test_reference_profile_does_not_import_optional_compiler():
    env = dict(
        os.environ,
        PARKVISION_REGISTRATION_BACKEND="reference",
        PYTHONPATH=str(Path(acceleration.__file__).parents[2]),
    )
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "import sys; from parkvision.detection.registration_acceleration "
            "import warm_registration_acceleration; "
            "assert warm_registration_acceleration()['backend']=='reference'; "
            "assert 'numba' not in sys.modules and 'llvmlite' not in sys.modules",
        ],
        env=env,
        check=True,
        capture_output=True,
    )
