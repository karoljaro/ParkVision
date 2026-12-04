"""Complete measured open rows only inside explicitly supplied physical boundaries."""

from dataclasses import dataclass, replace
from hashlib import sha256
from math import isfinite

import numpy as np

from ..domain.geometry import Point, Polygon
from .initialization import BoundaryEvidence, SlotCandidate
from .slot_proposal import SlotProposal


@dataclass(frozen=True, slots=True)
class RowCorridor:
    id: str
    source: str
    reference_pixel_sha256: str
    rear: tuple[tuple[float, float], ...]
    entrance: tuple[tuple[float, float], ...]
    image_size: tuple[int, int]
    max_extension_px: float = 0.0

    def __post_init__(self):
        if len(self.image_size) != 2 or any(
            type(v) is not int or v < 2 for v in self.image_size
        ):
            raise ValueError("Row guidance requires exact image dimensions")
        if not self.id or not self.source or len(self.reference_pixel_sha256) != 64:
            raise ValueError(
                "Row guidance requires identity, provenance and reference pin"
            )
        if not isfinite(self.max_extension_px) or self.max_extension_px < 0:
            raise ValueError("Invalid marking extension allowance")
        for path in (self.rear, self.entrance):
            if len(path) < 2 or any(
                len(p) != 2 or not all(isfinite(x) for x in p) for p in path
            ):
                raise ValueError("Physical boundaries require finite polylines")
            if any(a == b for a, b in zip(path, path[1:])):
                raise ValueError("Boundary has a repeated consecutive point")


def _intersection(start, end, boundary, extension):
    start, end = np.array(start), np.array(end)
    direction = end - start
    length = np.linalg.norm(direction)
    if length <= 1e-6:
        return None
    found = []
    for first, second in zip(boundary, boundary[1:]):
        first, second = np.array(first), np.array(second)
        matrix = np.column_stack((direction, first - second))
        if abs(np.linalg.det(matrix)) < 1e-8:
            continue
        t, u = np.linalg.solve(matrix, first - start)
        if (
            -extension / length <= t <= 1 + extension / length
            and -1e-8 <= u <= 1 + 1e-8
        ):
            point = start + t * direction
            if not any(np.linalg.norm(point - p[0]) < 1e-5 for p in found):
                found.append((point, t))
    return found[0] if len(found) == 1 else None


def complete_open_rows(result, frame, corridors):
    """Guides constrain depth; detected separators retain individual widths/angles.

    This is operator-assisted proposal generation, never a new approval. Missing
    or ambiguous source support still refuses a polygon. No vehicle outline is
    consulted and no repeated metric bay size is assumed.
    """
    if not corridors:
        return result
    digest = sha256(np.ascontiguousarray(frame.image)).hexdigest()
    if any(c.reference_pixel_sha256 != digest for c in corridors):
        raise ValueError("Row corridor belongs to a different reference image")
    height, width = frame.image.shape[:2]
    if any(tuple(c.image_size) != (width, height) for c in corridors):
        raise ValueError("Row corridor belongs to different image dimensions")
    candidates = list(result.candidates)
    for guide in corridors:
        if any(
            not (0 <= x < width and 0 <= y < height)
            for path in (guide.rear, guide.entrance)
            for x, y in path
        ):
            raise ValueError("Physical boundary lies outside the reference image")
        for row in result.rows:
            if row.geometry_kind != "open_ended" or len(row.positions) < 3:
                continue
            intersections = []
            for anchor, tip in zip(row.positions, row.separator_tips, strict=True):
                rear = _intersection(anchor, tip, guide.rear, guide.max_extension_px)
                front = _intersection(
                    anchor, tip, guide.entrance, guide.max_extension_px
                )
                intersections.append(
                    (rear, front)
                    if rear is not None and front is not None and rear[1] < front[1]
                    else None
                )
            for i, compatible in enumerate(row.compatible_pairs):
                first, second = intersections[i : i + 2]
                if not compatible or first is None or second is None:
                    continue
                rear_a, front_a = first[0][0], first[1][0]
                rear_b, front_b = second[0][0], second[1][0]
                vertices = [rear_a, rear_b, front_b, front_a]
                try:
                    polygon = Polygon(
                        tuple(
                            Point(float(x / (width - 1)), float(y / (height - 1)))
                            for x, y in vertices
                        )
                    )
                except ValueError:
                    continue
                ids = row.separator_ids[i : i + 2]
                boundaries = tuple(
                    BoundaryEvidence(tuple(a), tuple(b), kind, line_ids)
                    for a, b, kind, line_ids in [
                        (rear_a, rear_b, "estimated", ()),
                        (rear_b, front_b, "observed", (ids[1],)),
                        (front_b, front_a, "estimated", ()),
                        (front_a, rear_a, "observed", (ids[0],)),
                    ]
                )
                candidates.append(
                    SlotCandidate(
                        status="estimated",
                        proposal=SlotProposal(frame.camera_id, polygon),
                        boundaries=boundaries,
                        junction_ids=(),
                        reason="Operator corridor completes measured open row",
                        separator_ids=tuple(ids),
                        anchor_positions=(
                            tuple(row.positions[i]),
                            tuple(row.positions[i + 1]),
                        ),
                        geometry_kind="complete",
                        row_id=row.row_id,
                        operator_guidance=(guide.id, guide.source),
                    )
                )
    return replace(result, candidates=tuple(candidates))
