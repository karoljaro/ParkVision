import copy
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from parkvision.configuration import load_configuration
from parkvision.spatial.model import (
    load_map,
    map_from_camera,
    save_map,
    to_geojson,
    validate_map,
)
from parkvision.spatial.preview import comparison_image, map_svg
from parkvision.spatial.routing import shortest_route, validate_graph
from parkvision.spatial.transform import GroundTransform, orientation_axis, project


@pytest.fixture
def configuration():
    return load_configuration(
        Path(__file__).parents[1] / "examples/parking-setup-v1.json"
    )


@pytest.fixture
def spatial_map(configuration):
    return map_from_camera(
        configuration,
        "camera-east",
        "a" * 64,
        map_id="test-map",
        area_id="east",
        frame={
            "id": "pixels",
            "kind": "image",
            "units": "pixel",
            "axes": "x_right_y_down",
            "reference": "test-reference",
        },
    )


def transform():
    image = [(0, 0), (100, 0), (100, 100), (0, 100)]
    matrix = np.array([[0.1, 0.02, 3], [0.01, 0.15, 2], [0.001, 0.002, 1]])
    checks = [(20, 20), (80, 20), (50, 80)]
    return GroundTransform.fit(
        image,
        project(matrix, image),
        check_image=checks,
        check_map=project(matrix, checks),
    )


def test_homography_independent_checks_and_polygon_topology():
    fitted = transform()
    assert fitted.passes_checks(0.001)
    assert fitted.diagnostics()["check"]["image_max_px"] < 0.001
    assert len(fitted.polygon([(10, 10), (80, 15), (30, 70)])) == 3
    assert fitted.supported([(10, 10), (90, 90)])
    assert not fitted.supported([(10, 10), (101, 90)])
    bad = replace(fitted, check_map=tuple((x + 1, y) for x, y in fitted.check_map))
    assert not bad.passes_checks(1)


def test_fit_without_independent_checks_is_only_a_hypothesis():
    fitted = replace(transform(), check_image=(), check_map=())
    assert not fitted.passes_checks(1)
    assert fitted.diagnostics()["check"] is None
    assert orientation_axis([(0, 0), (1, 0), (1, 1), (0, 1)]) is None
    assert orientation_axis([(0, 0), (2, 0), (2, 1), (0, 1)]) == 0


def test_transform_rejects_reused_fit_check_and_degenerate_plane():
    good = transform()
    with pytest.raises(ValueError, match="distinct"):
        replace(good, check_image=(good.fit_image[0],), check_map=(good.fit_map[0],))
    with pytest.raises(ValueError):
        GroundTransform.fit(
            [(0, 0), (1, 0), (2, 0), (3, 0)], [(0, 0), (1, 0), (2, 0), (3, 0)]
        )
    with pytest.raises(ValueError):
        replace(good, matrix=((0, 0, 0), (0, 0, 0), (0, 0, 0)))


def test_polygon_cannot_cross_the_projective_horizon():
    good = transform()
    fitted = replace(good, matrix=((1, 0, 0), (0, 1, 0), (1, 0, -50)))
    with pytest.raises(ValueError, match="horizon"):
        fitted.polygon([(0, 0), (100, 0), (100, 100), (0, 100)])
    with pytest.raises(ValueError, match="horizon"):
        project(np.asarray(fitted.matrix), [(50, 10)])


def test_map_round_trip_keeps_physical_ids_without_promoting_approval(
    spatial_map, tmp_path
):
    path = tmp_path / "map.json"
    save_map(spatial_map, path)
    assert load_map(path) == spatial_map
    assert {f["slot_id"] for f in spatial_map["features"]} == {"slot-01", "slot-02"}
    assert {f["provenance"]["status"] for f in spatial_map["features"]} == {"inferred"}
    with pytest.raises(FileExistsError):
        save_map(spatial_map, path)
    with pytest.raises(ValueError, match="WGS84"):
        to_geojson(spatial_map)
    svg = map_svg(spatial_map)
    assert "slot-01" in svg and "pixel" in svg


def test_partial_camera_keeps_unmapped_physical_slots(configuration):
    data = map_from_camera(
        configuration,
        "camera-west",
        "a" * 64,
        map_id="partial",
        area_id="west",
        frame={
            "id": "west-pixels",
            "kind": "image",
            "units": "pixel",
            "axes": "x_right_y_down",
            "reference": "test",
        },
    )
    assert len(data["slots"]) == 2 and len(data["features"]) == 1
    assert data["features"][0]["slot_id"] == "slot-01"


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["features"][0].update(area_id="foreign"),
        lambda d: d["features"][0].update(slot_id="foreign"),
        lambda d: d["features"][0].update(coordinates=[[0, 0], [1, 1], [1, 0], [0, 1]]),
        lambda d: d["features"][0]["provenance"].update(status="operator_approved"),
        lambda d: d["features"][0]["provenance"].update(confidence=True),
        lambda d: d["features"][0].update(orientation_deg=180),
        lambda d: d["features"][1].update(slot_id="slot-01"),
        lambda d: d["cameras"][0]["projections"][0].update(slot_id="foreign"),
        lambda d: d["cameras"][0].update(configuration_sha256="unknown"),
        lambda d: d["cameras"][0].update(area_ids=["foreign-area"]),
        lambda d: d["frames"][0].update(kind="metric"),
        lambda d: d.update(schema_version=True),
        lambda d: d["areas"][0].update(parking_id="foreign"),
    ],
)
def test_map_rejects_invalid_relationships_and_claims(spatial_map, mutation):
    mutation(spatial_map)
    with pytest.raises(ValueError):
        validate_map(spatial_map)


def test_map_source_comparison_and_independent_local_frames(configuration):
    fitted = GroundTransform.fit(
        [(0, 0), (1279, 0), (1279, 719), (0, 719)], [(0, 0), (10, 0), (10, 7), (0, 7)]
    )
    data = map_from_camera(
        configuration,
        "camera-east",
        "a" * 64,
        map_id="rectified",
        area_id="east",
        frame={
            "id": "local",
            "kind": "schematic",
            "units": "local_unit",
            "axes": "x_right_y_down",
            "reference": "synthetic arbitrary scale",
        },
        transform=fitted,
    )
    result = comparison_image(
        data, "camera-east", np.zeros((719 + 1, 1279 + 1, 3), np.uint8), area_id="east"
    )
    assert result.dtype == np.uint8 and result.shape == (600, 1967, 3)
    with pytest.raises(ValueError, match="dimensions"):
        comparison_image(
            data, "camera-east", np.zeros((30, 40, 3), np.uint8), area_id="east"
        )


def test_geojson_requires_explicit_geographic_frame_and_closes_rings(spatial_map):
    data = copy.deepcopy(spatial_map)
    data["frames"][0].update(
        kind="geographic",
        units="degree",
        axes="longitude_latitude",
        reference="EPSG:4326",
    )
    for feature in data["features"]:
        feature["coordinates"] = [
            [17 + x / 100000, 51 + y / 100000] for x, y in feature["coordinates"]
        ]
    result = to_geojson(data)
    ring = result["features"][0]["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1]
    data["features"][0]["coordinates"][0][0] = 181
    with pytest.raises(ValueError):
        to_geojson(data)


def graph_for(data):
    return {
        "schema_version": 1,
        "map_id": data["id"],
        "map_revision": data["revision"],
        "weight_units": "relative",
        "nodes": [
            {
                "id": "entry",
                "area_id": "east",
                "point": [0, 0],
                "kind": "entrance",
                "slot_id": None,
            },
            {
                "id": "access",
                "area_id": "east",
                "point": [10, 0],
                "kind": "slot_access",
                "slot_id": "slot-01",
            },
        ],
        "edges": [
            {
                "id": "road",
                "from": "entry",
                "to": "access",
                "cost": 10.0,
                "status": "inferred",
                "source": "synthetic-road",
            }
        ],
    }


def test_routing_is_explicit_directed_versioned_and_does_not_approve_roads(spatial_map):
    graph = graph_for(spatial_map)
    assert (
        shortest_route(graph, spatial_map, "entry", "synthetic-parking", "slot-01")
        is None
    )
    route = shortest_route(
        graph, spatial_map, "entry", "synthetic-parking", "slot-01", allow_proposed=True
    )
    assert route["nodes"] == ["entry", "access"] and route["uses_proposed_roads"]
    graph["edges"][0].update({"from": "access", "to": "entry"})
    assert (
        shortest_route(
            graph,
            spatial_map,
            "entry",
            "synthetic-parking",
            "slot-01",
            allow_proposed=True,
        )
        is None
    )
    graph["map_revision"] += 1
    with pytest.raises(ValueError, match="version"):
        validate_graph(graph, spatial_map)


def test_dynamic_route_reselects_targets_and_honors_expiry_and_trust(spatial_map):
    from datetime import datetime, timedelta, timezone
    from parkvision.spatial.routing import route_to_available

    at = datetime(2000, 1, 1, tzinfo=timezone.utc)
    graph = graph_for(spatial_map)
    row = dict(
        parking_id="synthetic-parking",
        slot_id="slot-01",
        state="free",
        confirmed_available=True,
        valid_until=(at + timedelta(seconds=2)).isoformat(),
    )
    availability = dict(
        map_id=spatial_map["id"], map_revision=1, as_of=at.isoformat(), slots=[row]
    )
    assert (
        route_to_available(graph, spatial_map, "entry", availability, at=at)["status"]
        == "no_route"
    )
    result = route_to_available(
        graph, spatial_map, "entry", availability, at=at, allow_proposed=True
    )
    assert result["status"] == "route" and result["demonstration"]
    assert (
        route_to_available(
            graph,
            spatial_map,
            "entry",
            availability,
            at=at + timedelta(seconds=2),
            allow_proposed=True,
        )["status"]
        == "no_available_slot"
    )
    row.update(
        state="unknown",
        confirmed_available=False,
        estimate=dict(
            state="free",
            status="confirmed",
            trust_mode="demonstration",
            valid_until=row["valid_until"],
        ),
    )
    assert (
        route_to_available(
            graph, spatial_map, "entry", availability, at=at, allow_proposed=True
        )["status"]
        == "no_available_slot"
    )
    assert (
        route_to_available(
            graph,
            spatial_map,
            "entry",
            availability,
            at=at,
            allow_proposed=True,
            allow_demonstration=True,
        )["availability_trust_mode"]
        == "demonstration"
    )
    row["estimate"]["status"] = "held"
    assert (
        route_to_available(
            graph,
            spatial_map,
            "entry",
            availability,
            at=at,
            allow_proposed=True,
            allow_demonstration=True,
        )["status"]
        == "no_available_slot"
    )


def test_runtime_svg_cannot_promote_or_change_static_geometry(spatial_map):
    from parkvision.spatial.preview import runtime_svg

    original = copy.deepcopy(spatial_map)
    snapshot = dict(
        map_id=spatial_map["id"],
        map_revision=1,
        as_of="2000-01-01T00:00:00+00:00",
        slots=[
            dict(
                parking_id="synthetic-parking",
                slot_id="slot-01",
                state="unknown",
                estimate=dict(
                    state="free", status="confirmed", trust_mode="demonstration"
                ),
            )
        ],
    )
    svg = runtime_svg(spatial_map, snapshot, graph_for(spatial_map))
    assert "stroke-dasharray" in svg and "wolne*" in svg
    assert spatial_map == original
    with pytest.raises(ValueError, match="revisions"):
        runtime_svg(spatial_map, {**snapshot, "map_revision": 2})


def test_combination_keeps_independent_frames_and_rejects_identity_conflicts(
    spatial_map,
):
    from parkvision.spatial.model import combine_maps

    merged = combine_maps(
        [spatial_map, copy.deepcopy(spatial_map)], map_id="merged", revision=2
    )
    assert (
        len(merged["frames"]) == 1
        and merged["id"] == "merged"
        and merged["revision"] == 2
    )
    changed = copy.deepcopy(spatial_map)
    changed["frames"][0]["reference"] = "different-reference"
    with pytest.raises(ValueError, match="Conflicting frames"):
        combine_maps([spatial_map, changed], map_id="bad")
