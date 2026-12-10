"""Experimental routing on explicit directed roads, never inferred empty space."""

import heapq
from math import isfinite

from ..configuration import _record, _string
from .model import _coordinates, _index, validate_map


def validate_graph(graph, spatial_map):
    validate_map(spatial_map)
    _record(
        graph, "schema_version map_id map_revision weight_units nodes edges", "graph"
    )
    if (
        type(graph["schema_version"]) is not int
        or graph["schema_version"] != 1
        or graph["map_id"] != spatial_map["id"]
        or type(graph["map_revision"]) is not int
        or graph["map_revision"] != spatial_map["revision"]
        or graph["weight_units"] not in {"relative", "metre", "second"}
    ):
        raise ValueError("Graph/map version or weight units mismatch")
    areas = {a["id"]: a for a in spatial_map["areas"]}
    slots = {(s["parking_id"], s["id"]) for s in spatial_map["slots"]}
    slot_areas = {
        (areas[f["area_id"]]["parking_id"], f["slot_id"]): f["area_id"]
        for f in spatial_map["features"]
        if f["kind"] == "slot"
    }
    nodes = _index(graph["nodes"], ("id",))
    for node in nodes.values():
        _record(node, "id area_id point kind slot_id", "route node")
        if node["area_id"] not in areas or node["kind"] not in {
            "junction",
            "entrance",
            "exit",
            "slot_access",
            "connection",
        }:
            raise ValueError("Invalid route node area/kind")
        _coordinates([node["point"]], "Point")
        if node["kind"] == "slot_access":
            physical = areas[node["area_id"]]["parking_id"], node["slot_id"]
            if physical not in slots:
                raise ValueError("Access node references an unknown physical slot")
            if physical in slot_areas and node["area_id"] != slot_areas[physical]:
                raise ValueError(
                    "Access node must belong to the known slot geometry area"
                )
        elif node["slot_id"] is not None:
            raise ValueError("Only access nodes can reference a slot")
    edges = _index(graph["edges"], ("id",))
    for edge in edges.values():
        _record(edge, "id from to cost status source", "route edge")
        if (
            (edge["from"],) not in nodes
            or (edge["to"],) not in nodes
            or edge["from"] == edge["to"]
        ):
            raise ValueError("Invalid edge endpoints")
        cost = edge["cost"]
        if type(cost) not in (int, float) or not isfinite(cost) or cost <= 0:
            raise ValueError("Edge costs must be positive finite values")
        if edge["status"] not in {"detected", "inferred", "operator_approved"}:
            raise ValueError("Unknown road provenance")
        _string(edge["source"], "edge.source")


def shortest_route(
    graph, spatial_map, start, parking_id, slot_id, *, allow_proposed=False
):
    """Return directed access path; default excludes every unapproved road.

    Explicit cross-area/level connections carry operator-supplied costs. Their
    coordinates are never compared across unrelated local frames. Occupancy
    availability and vehicle clearance are separate, unimplemented constraints.
    """
    validate_graph(graph, spatial_map)
    nodes = {n["id"]: n for n in graph["nodes"]}
    if start not in nodes:
        raise ValueError("Unknown route start")
    areas = {a["id"]: a for a in spatial_map["areas"]}
    targets = {
        n["id"]
        for n in nodes.values()
        if n["kind"] == "slot_access"
        and n["slot_id"] == slot_id
        and areas[n["area_id"]]["parking_id"] == parking_id
    }
    if not targets:
        raise ValueError("No configured access point for this physical slot")
    outgoing = {n: [] for n in nodes}
    for edge in graph["edges"]:
        if edge["status"] == "operator_approved" or allow_proposed:
            outgoing[edge["from"]].append(edge)
    queue, best, previous = [(0.0, start)], {start: 0.0}, {}
    while queue:
        cost, current = heapq.heappop(queue)
        if cost != best[current]:
            continue
        if current in targets:
            path, edge_ids, proposed = [current], [], False
            while current != start:
                parent, edge = previous[current]
                proposed |= edge["status"] != "operator_approved"
                edge_ids.append(edge["id"])
                path.append(parent)
                current = parent
            return {
                "nodes": path[::-1],
                "edges": edge_ids[::-1],
                "cost": cost,
                "weight_units": graph["weight_units"],
                "uses_proposed_roads": proposed,
            }
        for edge in outgoing[current]:
            following = edge["to"]
            candidate = cost + edge["cost"]
            if candidate < best.get(following, float("inf")):
                best[following] = candidate
                previous[following] = current, edge
                heapq.heappush(queue, (candidate, following))
    return None


def route_to_available(
    graph,
    spatial_map,
    start,
    availability,
    *,
    at,
    allow_proposed=False,
    allow_demonstration=False,
):
    """Re-evaluate targets from a fresh snapshot; do not cache occupancy in geometry."""
    from datetime import datetime
    from ..publication import identity

    # Registry views are internal and have no publication identity. Published
    # documents must satisfy their declared envelope before routing reads rows.
    if "kind" in availability or "publication" in availability:
        identity(availability)
    elif "schema_version" in availability and (
        type(availability["schema_version"]) is not int
        or availability["schema_version"] != 1
    ):
        raise ValueError("Unsupported availability schema")

    validate_graph(graph, spatial_map)
    areas = {a["id"]: a for a in spatial_map["areas"]}
    access = {
        (areas[n["area_id"]]["parking_id"], n["slot_id"])
        for n in graph["nodes"]
        if n["kind"] == "slot_access"
    }
    if (availability["map_id"], availability["map_revision"]) != (
        spatial_map["id"],
        spatial_map["revision"],
    ):
        raise ValueError("Availability and route map revisions differ")
    observed = datetime.fromisoformat(availability["as_of"])
    if at.utcoffset() is None or observed.utcoffset() is None or observed > at:
        raise ValueError("Routing requires a valid coordinator timestamp")
    targets, routes = [], []
    for row in availability["slots"]:
        expiry, trust = row.get("valid_until"), "qualified"
        allowed = row.get("confirmed_available") is True and row["state"] == "free"
        estimate = row.get("estimate")
        if not allowed and allow_demonstration and estimate is not None:
            allowed = (
                estimate["trust_mode"] == "demonstration"
                and estimate["state"] == "free"
                and estimate["status"] == "confirmed"
            )
            expiry, trust = estimate["valid_until"], "demonstration"
        if not allowed or expiry is None or at >= datetime.fromisoformat(expiry):
            continue
        target = row["parking_id"], row["slot_id"]
        targets.append(target)
        route = (
            shortest_route(
                graph, spatial_map, start, *target, allow_proposed=allow_proposed
            )
            if target in access
            else None
        )
        if route is not None:
            routes.append((route["cost"], target, expiry, trust, route))
    base = dict(
        map_id=spatial_map["id"],
        map_revision=spatial_map["revision"],
        as_of=at.isoformat(),
        start=start,
    )
    if not routes:
        return {
            **base,
            "status": "no_route" if targets else "no_available_slot",
            "target": None,
            "route": None,
        }
    _, target, expiry, trust, route = min(routes, key=lambda r: (r[0], r[1]))
    return {
        **base,
        "status": "route",
        "target": {"parking_id": target[0], "slot_id": target[1]},
        "valid_until": expiry,
        "availability_trust_mode": trust,
        "demonstration": trust == "demonstration" or route["uses_proposed_roads"],
        "route": route,
    }
