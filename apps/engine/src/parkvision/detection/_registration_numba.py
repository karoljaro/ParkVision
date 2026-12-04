"""Optional compiled sampling, NCC and feature separation; no relaxed gates."""

import math
import numpy as np
from numba import njit, prange


@njit(cache=True, nogil=True, fastmath=False)
def distinct_indices(source, target, minimum):
    indices = np.empty(len(source), np.int64)
    count = 0
    for i in range(len(source)):
        near = False
        for j in range(count):
            other = indices[j]
            for points in (source, target):
                dx = points[i, 0] - points[other, 0]
                dy = points[i, 1] - points[other, 1]
                if math.sqrt(dx * dx + dy * dy) < minimum:
                    near = True
                    break
            if near:
                break
        if not near:
            indices[count] = i
            count += 1
    return indices[:count]


@njit(cache=True, nogil=True, fastmath=False)
def sample_one(image, x, y, size, result):
    # Preserve the float32 interpolation stage used by OpenCV on these images.
    left = np.float32(np.float32(x) - np.float32((size - 1) / 2))
    top = np.float32(np.float32(y) - np.float32((size - 1) / 2))
    ix, iy = math.floor(left), math.floor(top)
    a, b = np.float32(left - ix), np.float32(top - iy)
    u, v = np.float32(1) - a, np.float32(1) - b
    weights = (u * v, a * v, u * b, a * b)
    height, width = image.shape
    for row in range(size):
        ya, yb = min(max(iy + row, 0), height - 1), min(
            max(iy + row + 1, 0), height - 1
        )
        for col in range(size):
            xa, xb = min(max(ix + col, 0), width - 1), min(
                max(ix + col + 1, 0), width - 1
            )
            value = np.float32(image[ya, xa] * weights[0] + image[ya, xb] * weights[1])
            value = np.float32(value + image[yb, xa] * weights[2])
            result[row * size + col] = np.float32(value + image[yb, xb] * weights[3])


@njit(cache=True, nogil=True, fastmath=False)
def patches_serial(image, points, size):
    out = np.empty((len(points), size * size), np.float32)
    for i in range(len(points)):
        sample_one(image, points[i, 0], points[i, 1], size, out[i])
    return out


@njit(cache=True, nogil=True, fastmath=False, parallel=True)
def patches_parallel(image, points, size):
    out = np.empty((len(points), size * size), np.float32)
    for i in prange(len(points)):
        sample_one(image, points[i, 0], points[i, 1], size, out[i])
    return out


@njit(cache=True, nogil=True, fastmath=False, parallel=True)
def scores_parallel(reference, image, source, target, size):
    out = np.full(len(source), -1.0, np.float64)
    height, width = reference.shape
    margin = size // 2 + 1
    for i in prange(len(source)):
        sx, sy = source[i]
        tx, ty = target[i]
        if not (
            margin <= sx < width - margin
            and margin <= tx < width - margin
            and margin <= sy < height - margin
            and margin <= ty < height - margin
        ):
            continue
        a = np.empty(size * size, np.float32)
        b = np.empty(size * size, np.float32)
        sample_one(reference, tx, ty, size, a)
        sample_one(image, sx, sy, size, b)
        first, second = 0.0, 0.0
        for k in range(size * size):
            first += np.float64(a[k])
            second += np.float64(b[k])
        first /= size * size
        second /= size * size
        aa, bb, ab = 0.0, 0.0, 0.0
        for k in range(size * size):
            x, y = np.float64(a[k]) - first, np.float64(b[k]) - second
            aa += x * x
            bb += y * y
            ab += x * y
        if aa / (size * size) >= 9 and bb / (size * size) >= 9:
            out[i] = ab / (math.sqrt(aa) * math.sqrt(bb))
    return out
