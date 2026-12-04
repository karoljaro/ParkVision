"""Strict spatial-map v1 contract. Local coordinates are not GeoJSON."""

import json
from hashlib import sha256
from math import isfinite
from pathlib import Path

from ..configuration import _integer, _record, _string, _unique_object
from ..domain.identifiers import domain_id
from .transform import GroundTransform, orientation_axis, validate_polygon_coordinates

SCHEMA_VERSION = 1
KIND = "parkvision_spatial_map"
FRAME_UNITS = {
    "image": "pixel",
    "schematic": "local_unit",
    "metric": "metre",
    "geographic": "degree",
}
FEATURE_KINDS = {
    "slot",
    "boundary",
    "driveable",
    "lane",
    "entrance",
    "exit",
    "obstacle",
    "connection",
}


def _number(value):
    try:
        finite = type(value) in (int, float) and isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("Expected a finite coordinate")
    return value


def _coordinates(values, shape):
    if not isinstance(values, list) or not values:
        raise ValueError("Expected coordinates")
    for pair in values:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Expected coordinate pairs")
        for v in pair:
            _number(v)
    if shape == "Polygon":
        validate_polygon_coordinates(values)
    elif shape == "LineString":
        if len(values) < 2 or any(a == b for a, b in zip(values, values[1:])):
            raise ValueError("A line needs distinct consecutive points")
    elif shape != "Point" or len(values) != 1:
        raise ValueError("Unsupported geometry shape")


def _index(rows, fields):
    if not isinstance(rows, list):
        raise ValueError("Expected an array of records")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Expected a record")
        key = tuple(domain_id(row.get(f), f) for f in fields)
        if key in result:
            raise ValueError(f"Duplicate spatial identity: {key}")
        result[key] = row
    return result


def validate_map(data):
    """Validate relationships and geometry without approving or repairing them."""
    try:
        _validate_map(data)
    except (TypeError, KeyError, OverflowError) as error:
        raise ValueError("Malformed spatial map") from error


def _validate_map(data):
    _record(
        data,
        "schema_version kind id revision parkings frames areas slots features cameras",
        "map",
    )
    if (
        type(data["schema_version"]) is not int
        or data["schema_version"] != SCHEMA_VERSION
        or data["kind"] != KIND
    ):
        raise ValueError("Unsupported spatial map contract")
    domain_id(data["id"], "map.id")
    _integer(data["revision"], "revision", minimum=1)
    parkings = _index(data["parkings"], ("id",))
    frames = _index(data["frames"], ("id",))
    areas = _index(data["areas"], ("id",))
    slots = _index(data["slots"], ("parking_id", "id"))
    features = _index(data["features"], ("id",))
    cameras = _index(data["cameras"], ("parking_id", "camera_id"))
    if not parkings or not frames or not areas:
        raise ValueError("A map needs a parking, coordinate frame and area")
    for parking in parkings.values():
        _record(parking, "id name", "parking")
        _string(parking["name"], "parking.name")
    for frame in frames.values():
        _record(frame, "id kind units axes reference", "frame")
        if (
            frame["kind"] not in FRAME_UNITS
            or frame["units"] != FRAME_UNITS[frame["kind"]]
        ):
            raise ValueError("Coordinate kind/units mismatch")
        _string(frame["reference"], "frame.reference")
        expected_axes = (
            {"longitude_latitude"}
            if frame["kind"] == "geographic"
            else (
                {"x_right_y_down"}
                if frame["kind"] == "image"
                else {"x_right_y_down", "x_right_y_up"}
            )
        )
        if frame["axes"] not in expected_axes:
            raise ValueError("Invalid coordinate axes")
        if frame["kind"] == "geographic" and frame["reference"] != "EPSG:4326":
            raise ValueError("Geographic coordinates require WGS84 longitude/latitude")
    for area in areas.values():
        _record(area, "id parking_id frame_id name level", "area")
        if (area["parking_id"],) not in parkings or (area["frame_id"],) not in frames:
            raise ValueError("Area references unknown parking/frame")
        _string(area["name"], "area.name")
        if area["level"] is not None:
            _string(area["level"], "area.level")
    for slot in slots.values():
        _record(slot, "parking_id id label", "slot")
        if (slot["parking_id"],) not in parkings:
            raise ValueError("Slot references an unknown parking")
        if slot["label"] is not None:
            _string(slot["label"], "slot.label")
    positioned_slots = set()
    for feature in features.values():
        _record(
            feature,
            "id area_id kind shape coordinates slot_id orientation_deg provenance",
            "feature",
        )
        if (feature["area_id"],) not in areas or feature["kind"] not in FEATURE_KINDS:
            raise ValueError("Unknown feature kind or area")
        area = areas[(feature["area_id"],)]
        frame = frames[(area["frame_id"],)]
        _coordinates(feature["coordinates"], feature["shape"])
        if frame["kind"] == "geographic" and any(
            not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in feature["coordinates"]
        ):
            raise ValueError("Invalid WGS84 coordinates")
        orientation = feature["orientation_deg"]
        if orientation is not None and not 0 <= _number(orientation) < 180:
            raise ValueError("Orientation is an undirected axis in [0,180)")
        if feature["kind"] == "slot":
            key = (area["parking_id"], feature["slot_id"])
            if (
                key not in slots
                or key in positioned_slots
                or feature["shape"] != "Polygon"
            ):
                raise ValueError(
                    "Slot needs one physical identity and a unique polygon"
                )
            positioned_slots.add(key)
        elif feature["slot_id"] is not None:
            raise ValueError("Only a slot feature can bind a physical slot")
        provenance = _record(
            feature["provenance"],
            "status method source confidence approval_ref extrapolated",
            "provenance",
        )
        if provenance["status"] not in {"detected", "inferred", "operator_approved"}:
            raise ValueError("Unknown geometry provenance status")
        _string(provenance["method"], "provenance.method")
        _string(provenance["source"], "provenance.source")
        confidence = provenance["confidence"]
        if confidence is not None and not 0 <= _number(confidence) <= 1:
            raise ValueError("Confidence must be in [0,1] or null")
        if type(provenance["extrapolated"]) is not bool:
            raise ValueError("Expected an explicit extrapolation flag")
        if provenance["status"] == "operator_approved":
            _string(provenance["approval_ref"], "approval_ref")
        elif provenance["approval_ref"] is not None:
            raise ValueError("Proposals cannot carry an approval reference")
    for camera in cameras.values():
        _record(
            camera,
            "parking_id camera_id area_ids image_size configuration_revision "
            "configuration_sha256 projections transforms",
            "camera",
        )
        if (camera["parking_id"],) not in parkings:
            raise ValueError("Camera references an unknown parking")
        area_ids = camera["area_ids"]
        if (
            not isinstance(area_ids, list)
            or not area_ids
            or len(set(area_ids)) != len(area_ids)
            or any(
                (area_id,) not in areas
                or areas[(area_id,)]["parking_id"] != camera["parking_id"]
                for area_id in area_ids
            )
        ):
            raise ValueError("Camera coverage references unknown/foreign areas")
        if not isinstance(camera["image_size"], list) or len(camera["image_size"]) != 2:
            raise ValueError("Expected camera image dimensions")
        for dimension in camera["image_size"]:
            _integer(dimension, "image_size", minimum=2)
        _integer(camera["configuration_revision"], "configuration_revision", minimum=1)
        digest = camera["configuration_sha256"]
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
        ):
            raise ValueError("Expected configuration SHA256")
        projected = _index(camera["projections"], ("slot_id",))
        for projection in projected.values():
            _record(projection, "slot_id polygon", "projection")
            if (camera["parking_id"], projection["slot_id"]) not in slots:
                raise ValueError("Projection references an unknown physical slot")
            _coordinates(projection["polygon"], "Polygon")
            if any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in projection["polygon"]):
                raise ValueError("Camera projection must use normalized coordinates")
        transforms = _index(camera["transforms"], ("area_id",))
        for transform in transforms.values():
            _record(
                transform,
                "area_id matrix fit_image fit_map check_image check_map",
                "transform",
            )
            if transform["area_id"] not in area_ids:
                raise ValueError("Transform lies outside the declared camera coverage")
            if (transform["area_id"],) not in areas or areas[(transform["area_id"],)][
                "parking_id"
            ] != camera["parking_id"]:
                raise ValueError(
                    "Camera transform references another parking/unknown area"
                )
            GroundTransform(**{k: v for k, v in transform.items() if k != "area_id"})
            target_frame = frames[(areas[(transform["area_id"],)]["frame_id"],)]
            if target_frame["kind"] not in {"schematic", "metric"}:
                raise ValueError("Ground homography requires a local ground frame")
            width, height = camera["image_size"]
            if any(
                not (0 <= x <= width - 1 and 0 <= y <= height - 1)
                for x, y in transform["fit_image"] + transform["check_image"]
            ):
                raise ValueError("Ground control lies outside the reference image")


def load_map(path: Path):
    data = json.loads(
        path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object
    )
    validate_map(data)
    return data


def save_map(data, path: Path):
    validate_map(data)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def map_from_camera(
    configuration,
    camera_id,
    configuration_sha256,
    *,
    map_id,
    area_id,
    frame,
    transform=None,
):
    """Export existing camera ROIs as proposals, preserving every physical ID.

    Without calibration this is explicitly image space. A schematic homography
    does not establish physical scale, geographic position or operator approval.
    """
    width, height = configuration.camera_image_sizes[camera_id]
    projections = configuration.projections_for_camera(
        camera_id, image_width=width, image_height=height
    )
    if transform is None and frame["kind"] != "image":
        raise ValueError("A non-image map needs an explicit ground transform")
    if transform is not None and frame["kind"] in {"image", "geographic"}:
        raise ValueError("Ground homography targets a local schematic or metric plane")
    features = []
    for p in projections:
        pixels = [(v.x * (width - 1), v.y * (height - 1)) for v in p.polygon.vertices]
        coordinates = transform.polygon(pixels) if transform is not None else pixels
        identity = json.dumps(
            [configuration.parking.id, p.parking_slot_id], ensure_ascii=False
        ).encode()
        features.append(
            {
                "id": "slot-" + sha256(identity).hexdigest()[:24],
                "area_id": area_id,
                "kind": "slot",
                "shape": "Polygon",
                "coordinates": [list(v) for v in coordinates],
                "slot_id": p.parking_slot_id,
                "orientation_deg": orientation_axis(coordinates),
                "provenance": {
                    "status": "inferred",
                    "method": (
                        "image_to_ground_homography"
                        if transform
                        else "camera_projection"
                    ),
                    "source": configuration_sha256,
                    "confidence": None,
                    "approval_ref": None,
                    "extrapolated": transform is not None
                    and not transform.supported(pixels),
                },
            }
        )
    transforms = (
        []
        if transform is None
        else [
            {
                "area_id": area_id,
                **{
                    k: [list(v) for v in getattr(transform, k)]
                    for k in (
                        "matrix",
                        "fit_image",
                        "fit_map",
                        "check_image",
                        "check_map",
                    )
                },
            }
        ]
    )
    data = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "id": map_id,
        "revision": 1,
        "parkings": [
            {"id": configuration.parking.id, "name": configuration.parking.name}
        ],
        "frames": [frame],
        "areas": [
            {
                "id": area_id,
                "parking_id": configuration.parking.id,
                "frame_id": frame["id"],
                "name": area_id,
                "level": None,
            }
        ],
        "slots": [
            {"parking_id": s.parking_id, "id": s.id, "label": s.label}
            for s in configuration.slots
        ],
        "features": features,
        "cameras": [
            {
                "parking_id": configuration.parking.id,
                "camera_id": camera_id,
                "area_ids": [area_id],
                "image_size": [width, height],
                "configuration_revision": configuration.revision,
                "configuration_sha256": configuration_sha256,
                "projections": [
                    {
                        "slot_id": p.parking_slot_id,
                        "polygon": [[v.x, v.y] for v in p.polygon.vertices],
                    }
                    for p in projections
                ],
                "transforms": transforms,
            }
        ],
    }
    validate_map(data)
    return data


def to_geojson(data):
    """RFC7946 coordinates only; never relabel local metres or pixels as WGS84."""
    validate_map(data)
    frames = {f["id"]: f for f in data["frames"]}
    areas = {a["id"]: a for a in data["areas"]}
    if any(frames[a["frame_id"]]["kind"] != "geographic" for a in data["areas"]):
        raise ValueError(
            "GeoJSON export requires explicit WGS84 georeference for every area"
        )
    features = []
    for feature in data["features"]:
        points = feature["coordinates"]
        following = points[1:] + (points[:1] if feature["shape"] == "Polygon" else [])
        if any(abs(a[0] - b[0]) > 180 for a, b in zip(points, following)):
            raise ValueError("Split antimeridian geometry before GeoJSON export")
        if feature["shape"] == "Polygon":
            signed_area = sum(
                a[0] * b[1] - b[0] * a[1]
                for a, b in zip(points, points[1:] + points[:1])
            )
            if signed_area < 0:
                points = points[::-1]
        coordinates = (
            [points + [points[0]]]
            if feature["shape"] == "Polygon"
            else points[0] if feature["shape"] == "Point" else points
        )
        features.append(
            {
                "type": "Feature",
                "id": feature["id"],
                "geometry": {"type": feature["shape"], "coordinates": coordinates},
                "properties": {
                    **{
                        k: v
                        for k, v in feature.items()
                        if k not in {"coordinates", "shape"}
                    },
                    "parking_id": areas[feature["area_id"]]["parking_id"],
                    "map_id": data["id"],
                    "map_revision": data["revision"],
                },
            }
        )
    return {
        "type": "FeatureCollection",
        "map_id": data["id"],
        "map_revision": data["revision"],
        "features": features,
    }


def combine_maps(maps, *, map_id, revision=1):
    """Keep independently calibrated frames; never infer a transform between areas."""
    from copy import deepcopy

    if not maps:
        raise ValueError("At least one map is required")
    combined = dict(
        schema_version=SCHEMA_VERSION,
        kind=KIND,
        id=map_id,
        revision=revision,
        parkings=[],
        frames=[],
        areas=[],
        slots=[],
        features=[],
        cameras=[],
    )
    identities = {
        "parkings": ("id",),
        "frames": ("id",),
        "areas": ("id",),
        "slots": ("parking_id", "id"),
        "features": ("id",),
        "cameras": ("parking_id", "camera_id"),
    }
    for field, keys in identities.items():
        rows = {}
        for data in maps:
            validate_map(data)
            for row in data[field]:
                identity = tuple(row[key] for key in keys)
                if identity in rows and rows[identity] != row:
                    raise ValueError(f"Conflicting {field} identity: {identity}")
                rows[identity] = deepcopy(row)
        combined[field] = list(rows.values())
    validate_map(combined)
    return combined
