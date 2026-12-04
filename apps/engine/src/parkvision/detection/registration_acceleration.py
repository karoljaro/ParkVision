"""Explicit process profile; reference operation never requires Numba."""

import os
from pathlib import Path
from threading import Lock
from time import perf_counter

import numpy as np

_lock = Lock()
_kernels = None
_description = {}


def registration_kernels():
    """Set the profile before starting streams; never change it during a run."""
    backend = os.environ.get("PARKVISION_REGISTRATION_BACKEND", "reference")
    if backend == "reference":
        return None
    if backend != "numba":
        raise ValueError("Registration backend must be reference or numba")
    global _kernels
    with _lock:
        if _kernels is not None:
            return _kernels
        os.environ.setdefault("NUMBA_NUM_THREADS", "2")
        os.environ.setdefault("NUMBA_THREADING_LAYER", "threadsafe")
        os.environ.setdefault(
            "NUMBA_CACHE_DIR",
            str(
                Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
                / "parkvision"
                / "numba"
            ),
        )
        try:
            import numba
            from . import _registration_numba as kernels
        except ImportError as error:
            raise RuntimeError(
                "Numba profile requires parkvision-engine[jit]"
            ) from error
        if numba.config.THREADING_LAYER == "workqueue":
            raise ValueError("Concurrent camera workers require a threadsafe layer")
        image = np.zeros((64, 64), np.float32)
        points = np.full((32, 2), 32.0)
        kernels.patches_serial(image, points, 21)
        kernels.patches_parallel(image, points, 21)
        kernels.scores_parallel(image, image, points, points, 21)
        kernels.distinct_indices(points, points, 12.0)
        descriptors = np.zeros((32, 4), np.uint64)
        kernels.hamming_nearest(
            points, points, descriptors, descriptors, np.ones(32), False
        )
        if numba.threading_layer() == "workqueue":
            raise ValueError("Concurrent camera workers require a threadsafe layer")
        _description.update(
            numba_version=numba.__version__,
            threads=numba.get_num_threads(),
            threading_layer=numba.threading_layer(),
            fastmath=False,
            local_orb_matcher="exact_mutual_hamming",
            cache_dir=os.environ["NUMBA_CACHE_DIR"],
        )
        _kernels = kernels
        return _kernels


def warm_registration_acceleration():
    """Compile/load supported signatures before decoders and source clocks start."""
    started = perf_counter()
    kernels = registration_kernels()
    return {
        "backend": "numba" if kernels is not None else "reference",
        **(_description if kernels is not None else {}),
        "warmup_seconds": perf_counter() - started,
    }
