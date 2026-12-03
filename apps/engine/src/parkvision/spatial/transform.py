"""Planar image-to-map hypotheses with explicit independent control points."""

from dataclasses import dataclass
from math import isfinite

import cv2
import numpy as np

from ..domain.geometry import Point, Polygon


def _points(values):
    if any(
        isinstance(v, (bool, np.bool_))
        or not isinstance(v, (int, float, np.integer, np.floating))
        for pair in values
        for v in pair
    ):
        raise ValueError("Control coordinates must be numbers")
    result = np.asarray(values, dtype=np.float64)
    if result.ndim != 2 or result.shape[1] != 2 or not np.isfinite(result).all():
        raise ValueError("Expected finite two-dimensional points")
    return result


def validate_polygon_coordinates(points):
    """Reuse image-polygon invariants after an isotropic translation/scale.

    The domain Point is intentionally normalized. This validation changes no
    stored world coordinates and preserves intersections, angles and topology.
    """
    points = _points(points)
    shifted = points - points.min(axis=0)
    extent = np.max(shifted)
    if not isfinite(extent) or extent <= 0:
        raise ValueError("Degenerate spatial polygon")
    normalized = shifted / extent
    Polygon(tuple(Point(float(x), float(y)) for x, y in normalized))


def project(matrix, points):
    """Reject points at the projective horizon rather than emitting infinities."""
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
        raise ValueError("Expected a finite 3x3 projective matrix")
    points = _points(points)
    homogeneous = np.column_stack((points, np.ones(len(points)))) @ matrix.T
    divisor = homogeneous[:, 2]
    scale = np.linalg.norm(matrix[2]) * np.linalg.norm(
        np.column_stack((points, np.ones(len(points)))), axis=1
    )
    if np.any(np.abs(divisor) <= 1e-10 * scale):
        raise ValueError("Geometry touches the projective horizon")
    result = homogeneous[:, :2] / divisor[:, None]
    if not np.isfinite(result).all():
        raise ValueError("Non-finite transformed geometry")
    return result


@dataclass(frozen=True, slots=True)
class GroundTransform:
    """Image pixel centres to one local ground plane, never a camera pose proof."""

    matrix: tuple[tuple[float, ...], ...]
    fit_image: tuple[tuple[float, float], ...]
    fit_map: tuple[tuple[float, float], ...]
    check_image: tuple[tuple[float, float], ...] = ()
    check_map: tuple[tuple[float, float], ...] = ()

    def __post_init__(self):
        for field in ("matrix", "fit_image", "fit_map", "check_image", "check_map"):
            object.__setattr__(
                self, field, tuple(tuple(p) for p in getattr(self, field))
            )
        matrix = np.asarray(self.matrix, dtype=np.float64)
        if any(
            isinstance(v, (bool, np.bool_))
            or not isinstance(v, (int, float, np.integer, np.floating))
            for row in self.matrix
            for v in row
        ):
            raise ValueError("Transform coefficients must be numbers")
        if (
            matrix.shape != (3, 3)
            or not np.isfinite(matrix).all()
            or np.linalg.matrix_rank(matrix) != 3
            or len(self.fit_image) < 4
            or len(self.fit_image) != len(self.fit_map)
            or len(self.check_image) != len(self.check_map)
        ):
            raise ValueError("Invalid ground transform")
        for values in (self.fit_image, self.fit_map):
            points = _points(values)
            if np.linalg.matrix_rank(points - points.mean(axis=0)) < 2:
                raise ValueError("Control points must span a plane")
        for fit, check in (
            (self.fit_image, self.check_image),
            (self.fit_map, self.check_map),
        ):
            all_points = _points(fit + check)
            distances = np.linalg.norm(
                all_points[:, None] - all_points[None, :], axis=2
            )
            np.fill_diagonal(distances, np.inf)
            if np.min(distances) <= 1e-9:
                raise ValueError("FIT and CHECK coordinates must be distinct")

    @classmethod
    def fit(cls, image_points, map_points, *, check_image=(), check_map=()):
        image, target = _points(image_points), _points(map_points)
        if len(image) < 4 or len(image) != len(target):
            raise ValueError("At least four paired FIT points are required")
        matrix, _ = cv2.findHomography(image, target, method=0)
        if matrix is None:
            raise ValueError("Degenerate control point geometry")
        return cls(
            tuple(map(tuple, matrix.tolist())),
            tuple(map(tuple, image.tolist())),
            tuple(map(tuple, target.tolist())),
            tuple(check_image),
            tuple(check_map),
        )

    def polygon(self, points):
        points = _points(points)
        matrix = np.asarray(self.matrix)
        divisor = np.column_stack((points, np.ones(len(points)))) @ matrix[2]
        if np.min(divisor) <= 0 <= np.max(divisor):
            raise ValueError("Polygon crosses the projective horizon")
        transformed = project(matrix, points)
        # Reuse the engine's arbitrary simple polygon validator.
        validate_polygon_coordinates(transformed)
        return tuple(map(tuple, transformed.tolist()))

    def supported(self, points):
        hull = cv2.convexHull(np.float32(self.fit_image))
        return all(
            cv2.pointPolygonTest(hull, tuple(map(float, p)), False) >= 0 for p in points
        )

    def diagnostics(self):
        matrix = np.asarray(self.matrix)
        inverse = np.linalg.inv(matrix)
        result = {
            "check_count": len(self.check_image),
            "fit_count": len(self.fit_image),
        }
        for label, image, target in (
            ("fit", self.fit_image, self.fit_map),
            ("check", self.check_image, self.check_map),
        ):
            if image:
                map_error = np.linalg.norm(project(matrix, image) - target, axis=1)
                pixel_error = np.linalg.norm(project(inverse, target) - image, axis=1)
                result[label] = {
                    "map_rmse": float(np.sqrt(np.mean(map_error**2))),
                    "map_max": float(np.max(map_error)),
                    "image_rmse_px": float(np.sqrt(np.mean(pixel_error**2))),
                    "image_max_px": float(np.max(pixel_error)),
                }
            else:
                result[label] = None
        return result

    def passes_checks(self, max_image_error_px):
        """Numerical check only; physical independence and scale require review."""
        if not isfinite(max_image_error_px) or max_image_error_px <= 0:
            raise ValueError("Expected a positive pixel error limit")
        diagnostics = self.diagnostics()
        if len(self.check_image) < 3:
            return False
        points = _points(self.check_image)
        if np.linalg.matrix_rank(points - points.mean(axis=0)) < 2:
            return False
        return all(
            diagnostics[k]["image_max_px"] <= max_image_error_px
            for k in ("fit", "check")
        )


def orientation_axis(points):
    """Undirected principal axis in [0,180); square/ambiguous shapes have no axis."""
    points = _points(points)
    eigenvalues, vectors = np.linalg.eigh(np.cov(points.T))
    if eigenvalues[1] <= 1.05 * eigenvalues[0]:
        return None
    x, y = vectors[:, 1]
    return float(np.degrees(np.arctan2(y, x)) % 180)
