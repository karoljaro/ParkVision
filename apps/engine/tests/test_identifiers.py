"""The v1 reader also accepts the legacy session IDs emitted before consolidation."""

import pytest

from parkvision.domain.identifiers import (
    MAX_GENERATION,
    effective_session_id,
    read_session_id,
    requested_session_id,
)

RUN_ID = "be1ab379dae74836a2f43aa5a290669c"
LEGACY_MAX_NAME = "a" * 120 + "/ /" + "b" * 82


@pytest.mark.parametrize("name", ["night/ /shift", "noc.Ż:-/   / /A", LEGACY_MAX_NAME])
def test_legacy_v1_session_ids_are_read_without_normalization(name):
    effective = f"{name}/{RUN_ID}/0"
    assert read_session_id(effective, RUN_ID) == name
    with pytest.raises(ValueError):
        requested_session_id(name)


def test_current_session_still_roundtrips_at_the_maximum_lengths():
    name = "Ż+" * 60 + "/" + "e\u0301" * 42
    effective = effective_session_id(requested_session_id(name), RUN_ID, MAX_GENERATION)

    assert len(name) == 205
    assert len(effective) == 251
    assert read_session_id(effective, RUN_ID) == name


@pytest.mark.parametrize(
    "name,run,generation",
    [
        (" night/ /shift", RUN_ID, "0"),
        ("night/ /shift ", RUN_ID, "0"),
        ("night/ /shift+", RUN_ID, "0"),
        ("night/ /sh\tift", RUN_ID, "0"),
        ("night// /shift", RUN_ID, "0"),
        ("a" * 121 + "/ /b", RUN_ID, "0"),
        (LEGACY_MAX_NAME, RUN_ID, "10"),
        ("night/ /shift", "test-run", "0"),
        ("night/ /shift", RUN_ID, "00"),
        ("night/ /shift", RUN_ID, "١"),
        ("night/ /shift", RUN_ID, "-1"),
        ("night/ /shift", RUN_ID, "1000000000000"),
    ],
)
def test_legacy_read_does_not_accept_ids_outside_the_original_producer_contract(
    name, run, generation
):
    with pytest.raises(ValueError):
        read_session_id(f"{name}/{run}/{generation}", run)


def test_legacy_read_rejects_a_mismatched_run_id():
    with pytest.raises(ValueError):
        read_session_id(f"night/ /shift/{RUN_ID}/0", "a" * 32)
