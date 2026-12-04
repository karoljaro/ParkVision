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
    )
    before = {name: list(getattr(kernels, name).signatures) for name in names}
    registration._patches(image, points, 11)
    registration._patches(image, points[:3], 21)
    registration._batch_scores(image, image, points, points, 11)
    registration._distinct_points(points, points)
    after = {name: list(getattr(kernels, name).signatures) for name in names}
    assert before == after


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
