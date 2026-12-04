from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256

import numpy as np
import pytest

from parkvision.capture.frame import Frame
from parkvision.detection.initialization import GeometryInitialization, RowEvidence
from parkvision.detection.row_corridor import RowCorridor, complete_open_rows
from parkvision.detection.topology_candidate import TopologyCandidates


def scene():
    frame = Frame(
        "camera",
        0,
        datetime(2000, 1, 1, tzinfo=timezone.utc),
        np.zeros((200, 200, 3), np.uint8),
    )
    row = RowEvidence(
        None,
        0,
        (1, 2, 3),
        (),
        ((30.0, 40.0), (70.0, 43.0), (130.0, 46.0)),
        (True, True),
        "measured open row",
        geometry_kind="open_ended",
        separator_tips=((20.0, 140.0), (70.0, 150.0), (150.0, 135.0)),
        row_id=0,
    )
    geometry = GeometryInitialization(
        (), (), (), TopologyCandidates((), (), (), ()), (), (), rows=(row,)
    )
    guide = RowCorridor(
        "row",
        "explicit-test-boundaries",
        sha256(frame.image).hexdigest(),
        ((10.0, 30.0), (180.0, 45.0)),
        ((10.0, 145.0), (180.0, 135.0)),
        (200, 200),
        20.0,
    )
    return frame, geometry, guide


def test_variable_width_and_orientation_are_measured_without_approving_geometry():
    frame, geometry, guide = scene()
    result = complete_open_rows(geometry, frame, [guide])
    assert len(result.candidates) == 2
    assert not geometry.candidates
    assert all(
        c.status == "estimated"
        and c.operator_guidance == ("row", "explicit-test-boundaries")
        for c in result.candidates
    )
    assert (
        result.candidates[0].proposal.polygon.area
        != result.candidates[1].proposal.polygon.area
    )
    first, second = [c.proposal.polygon.vertices for c in result.candidates]
    assert first[1] == second[0] and first[2] == second[3]


def test_absent_ambiguous_or_mismatched_guidance_cannot_invent_depth():
    frame, geometry, guide = scene()
    assert complete_open_rows(geometry, frame, ()) is geometry
    with pytest.raises(ValueError, match="different reference"):
        complete_open_rows(
            geometry, frame, [replace(guide, reference_pixel_sha256="0" * 64)]
        )
    assert not complete_open_rows(
        geometry,
        frame,
        [replace(guide, entrance=((1.0, 190.0), (198.0, 190.0)), max_extension_px=0)],
    ).candidates
    ambiguous = replace(
        guide, entrance=((1.0, 80.0), (180.0, 80.0), (1.0, 120.0), (180.0, 120.0))
    )
    assert not complete_open_rows(geometry, frame, [ambiguous]).candidates


def test_unjustified_row_adjacency_is_not_completed():
    frame, geometry, guide = scene()
    geometry = replace(
        geometry, rows=(replace(geometry.rows[0], compatible_pairs=(False, True)),)
    )
    assert len(complete_open_rows(geometry, frame, [guide]).candidates) == 1
    with pytest.raises(ValueError, match="outside"):
        complete_open_rows(
            geometry, frame, [replace(guide, rear=((-1.0, 30.0), (180.0, 45.0)))]
        )


def test_pixel_pin_cannot_be_reused_with_another_coordinate_shape():
    frame, geometry, guide = scene()
    reshaped = replace(frame, image=frame.image.reshape(100, 400, 3))
    assert sha256(reshaped.image).hexdigest() == sha256(frame.image).hexdigest()
    with pytest.raises(ValueError, match="dimensions"):
        complete_open_rows(geometry, reshaped, [guide])
