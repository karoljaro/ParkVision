"""Static diagnostic map and source comparison; no application frontend."""

from html import escape

import cv2
import numpy as np

from .model import validate_map


def _label(data, area_id, feature):
    area = next(a for a in data["areas"] if a["id"] == area_id)
    for slot in data["slots"]:
        if (
            slot["parking_id"] == area["parking_id"]
            and slot["id"] == feature["slot_id"]
        ):
            return slot["label"] or slot["id"][-18:]
    return feature["id"][-18:]


def _layout(data, area_id, width, height):
    features = [f for f in data["features"] if f["area_id"] == area_id]
    if not features:
        return features, lambda p: (width / 2, height / 2)
    points = np.float64([p for f in features for p in f["coordinates"]])
    lower, upper = points.min(axis=0), points.max(axis=0)
    scale = min(
        (width - 100) / max(upper[0] - lower[0], 1e-9),
        (height - 110) / max(upper[1] - lower[1], 1e-9),
    )
    area = next(a for a in data["areas"] if a["id"] == area_id)
    frame = next(f for f in data["frames"] if f["id"] == area["frame_id"])

    def canvas(p):
        x, y = (np.asarray(p) - lower) * scale + (50, 60)
        if frame["axes"] in {"x_right_y_up", "longitude_latitude"}:
            y = height - y
        return float(x), float(y)

    return features, canvas


def map_svg(data):
    validate_map(data)
    width, panel = 1000, 650
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{panel * len(data["areas"])}" '
        f'viewBox="0 0 {width} {panel * len(data["areas"])}">',
        '<rect width="100%" height="100%" fill="#f4f6fa"/>',
    ]
    for index, area in enumerate(data["areas"]):
        frame = next(f for f in data["frames"] if f["id"] == area["frame_id"])
        features, canvas = _layout(data, area["id"], width, panel)
        lines.append(f'<g transform="translate(0,{index * panel})">')
        title = f'{area["name"]} | {frame["kind"]} | {frame["units"]} | {frame["axes"]}'
        lines.append(
            '<text x="30" y="30" font-family="sans-serif" '
            f'font-size="19">{escape(title)}</text>'
        )
        for feature in features:
            lines.append(
                f'<g><title>{escape(feature["slot_id"] or feature["id"])}</title>'
            )
            points = [canvas(p) for p in feature["coordinates"]]
            vertices = " ".join(f"{x:.3f},{y:.3f}" for x, y in points)
            color = "#d97315" if feature["provenance"]["extrapolated"] else "#2459a6"
            if feature["shape"] == "Polygon":
                lines.append(
                    f'<polygon points="{vertices}" fill="{color}" '
                    f'fill-opacity="0.13" stroke="{color}" stroke-width="2"/>'
                )
            elif feature["shape"] == "LineString":
                lines.append(
                    f'<polyline points="{vertices}" fill="none" '
                    f'stroke="{color}" stroke-width="3"/>'
                )
            else:
                lines.append(
                    f'<circle cx="{points[0][0]:.3f}" cy="{points[0][1]:.3f}" '
                    f'r="5" fill="{color}"/>'
                )
            center = np.mean(points, axis=0)
            label = escape(_label(data, area["id"], feature))
            lines.append(
                f'<text x="{center[0]:.3f}" y="{center[1]:.3f}" '
                f'text-anchor="middle" font-family="sans-serif" '
                f'font-size="15">{label}</text>'
            )
            lines.append("</g>")
        lines.append(
            '<text x="30" y="630" font-family="sans-serif" font-size="13">'
            "Geometry only. Orange: outside FIT support. "
            "No Occupancy or automatic approval.</text></g>"
        )
    return "\n".join(lines + ["</svg>"])


def comparison_image(data, camera_id, reference, *, area_id):
    validate_map(data)
    views = [
        c
        for c in data["cameras"]
        if c["camera_id"] == camera_id
        and any(t["area_id"] == area_id for t in c["transforms"])
    ]
    if len(views) != 1:
        raise ValueError("Select exactly one camera/area transform")
    view = views[0]
    if list(reference.shape[1::-1]) != view["image_size"]:
        raise ValueError("Diagnostic reference dimensions differ from camera")
    width, height = view["image_size"]
    source = reference.copy()
    labels = {
        (s["parking_id"], s["id"]): s["label"] or s["id"][-18:] for s in data["slots"]
    }
    for projection in view["projections"]:
        polygon = np.rint(
            np.float64(projection["polygon"]) * (width - 1, height - 1)
        ).astype(np.int32)
        cv2.polylines(source, [polygon], True, (0, 210, 255), 3)
        center = tuple(np.mean(polygon, axis=0).astype(int))
        label = labels[(view["parking_id"], projection["slot_id"])]
        cv2.putText(
            source,
            label,
            center,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 0, 0),
            3,
        )
        cv2.putText(
            source,
            label,
            center,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 210, 255),
            1,
        )
    features, canvas = _layout(data, area_id, 900, 600)
    origin = np.array(canvas((0, 0)))
    xaxis, yaxis = np.array(canvas((1, 0))) - origin, np.array(canvas((0, 1))) - origin
    affine = np.array(
        [[xaxis[0], yaxis[0], origin[0]], [xaxis[1], yaxis[1], origin[1]], [0, 0, 1]]
    )
    transform = next(t for t in view["transforms"] if t["area_id"] == area_id)
    bird = cv2.warpPerspective(
        reference,
        affine @ np.asarray(transform["matrix"]),
        (900, 600),
        borderValue=(240, 240, 240),
    )
    for feature in features:
        if feature["shape"] != "Polygon":
            continue
        polygon = np.rint([canvas(p) for p in feature["coordinates"]]).astype(np.int32)
        cv2.polylines(bird, [polygon], True, (0, 190, 255), 2)
        center = tuple(np.mean(polygon, axis=0).astype(int))
        cv2.putText(
            bird,
            _label(data, area_id, feature),
            center,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 0, 0),
            2,
        )
    source = cv2.resize(source, (round(width * 600 / height), 600))
    area = next(a for a in data["areas"] if a["id"] == area_id)
    frame = next(f for f in data["frames"] if f["id"] == area["frame_id"])
    for image, title in (
        (source, "SOURCE CAMERA GEOMETRY"),
        (bird, f'{frame["kind"].upper()} | {frame["units"]} | GEOMETRY PROPOSAL'),
    ):
        cv2.rectangle(image, (0, 0), (image.shape[1], 40), (25, 25, 25), -1)
        cv2.putText(
            image, title, (15, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1
        )
    return np.hstack((source, bird))
