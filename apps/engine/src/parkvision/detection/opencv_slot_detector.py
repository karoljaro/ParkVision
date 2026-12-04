from math import hypot
from dataclasses import replace

import cv2
import numpy as np

from ..capture.frame import Frame
from ..domain.types import CameraId
from .initialization import GeometryInitialization, RowEvidence
from .line_segment import LineSegment
from .marking_fragments import recover_marking_fragments
from .marking_pair import MarkingPair
from .marking_topology import find_topology_candidates
from .row_reconstruction import reconstruct_open_rows
from .slot_assembly import assemble_slots
from .slot_detector import SlotDetector
from .slot_proposal import SlotProposal
from .segment_group import SegmentGroup
from .topology_support_measurement import measure_topology_support


class OpenCVSlotDetector(SlotDetector):
    """Generate unapproved whole-slot proposals from a reference frame."""

    def __init__(self) -> None:
        self._lsd = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)

    def extract_segments(self, frame: Frame) -> tuple[LineSegment, ...]:
        """Extract all LSD segments from a non-empty uint8 BGR frame.

        Coordinates stay in pixels and retain subpixel precision. Segment IDs
        start at zero for each call and do not identify physical markings.
        """
        image = frame.image
        if image.dtype != np.uint8:
            raise TypeError(f"Expected uint8 image, got {image.dtype}")
        if image.ndim != 3 or image.shape[2] != 3:
            raise ValueError("Expected a BGR image with shape (height, width, 3)")
        if image.shape[0] == 0 or image.shape[1] == 0:
            raise ValueError("Expected a non-empty image")

        # LSD performs its own smoothing; avoid an additional blur at this stage.
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        lines, _, _, _ = self._lsd.detect(gray)
        if lines is None:
            return ()

        return tuple(
            LineSegment(
                segment_id=segment_id,
                start=(float(x1), float(y1)),
                end=(float(x2), float(y2)),
            )
            for segment_id, (x1, y1, x2, y2) in enumerate(lines.reshape(-1, 4))
        )

    def detect(self, frame: Frame) -> tuple[SlotProposal, ...]:
        return tuple(
            candidate.proposal
            for candidate in self.analyze(frame).candidates
            if candidate.proposal is not None
        )

    def analyze(self, frame: Frame, *, corridors=()) -> GeometryInitialization:
        """Retain the evidence needed to review detected and unresolved slots."""
        segments = self.extract_segments(frame)
        height, width = frame.image.shape[:2]
        scale = max(0.5, hypot(width, height) / 1440.0)
        fitted, sources, pairs = recover_marking_fragments(frame.image, segments, scale)
        result = self.assemble_evidence(frame, segments, fitted, sources, pairs)
        if corridors:
            from .row_corridor import complete_open_rows

            result = complete_open_rows(result, frame, corridors)
        return result

    def assemble_evidence(
        self,
        frame: Frame,
        segments: tuple[LineSegment, ...],
        fitted: tuple[LineSegment, ...],
        sources: dict[int, SegmentGroup],
        pairs: tuple[MarkingPair, ...],
    ) -> GeometryInitialization:
        """Use the same topology and assembly for single and fused observations."""
        height, width = frame.image.shape[:2]
        scale = max(0.5, hypot(width, height) / 1440.0)
        paired_ids = {edge.segment_id for pair in pairs for edge in pair.edges}
        topology = find_topology_candidates(
            pairs,
            tuple(line for line in fitted if line.segment_id not in paired_ids),
            endpoint_tolerance_px=5 * scale,
            max_extension_px=14 * scale,
            dedup_radius_px=5 * scale,
            min_context_length_px=25 * scale,
        )
        support = measure_topology_support(
            topology,
            pairs,
            sources,
            junction_radius_px=5 * scale,
            arm_length_px=18 * scale,
        )
        rows: list[RowEvidence] = []
        candidates = assemble_slots(
            CameraId(frame.camera_id),
            width,
            height,
            pairs,
            topology,
            support,
            sources,
            row_diagnostics=rows,
        )
        open_rows, partials = reconstruct_open_rows(
            width, height, pairs, topology, support, sources, tuple(rows), candidates
        )
        if partials:
            partial_keys = {frozenset(item.separator_ids) for item in partials}
            candidates = (
                tuple(
                    item
                    for item in candidates
                    if item.proposal is not None
                    or (
                        item.separator_ids
                        and frozenset(item.separator_ids) not in partial_keys
                    )
                )
                + partials
            )
        rows = [replace(row, row_id=index) for index, row in enumerate(rows)]
        rows.extend(open_rows)
        return GeometryInitialization(
            segments,
            fitted,
            pairs,
            topology,
            support,
            candidates,
            tuple(sources.items()),
            tuple(rows),
        )
