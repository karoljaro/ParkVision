"""Stateless bounded facade of Engine routing; runs in the Agent base environment."""
from datetime import datetime, timezone
import time
from . import integration_pb2 as p
from .files import SafetyError
from .source import loads, utc
from parkvision.spatial.routing import route_to_available, validate_graph


def calculate(unit, query, parking, *, now=None):
    now = now or datetime.now(timezone.utc)
    if (not query.HasField("map") or query.map.id != unit.spatial["id"]
        or query.map.revision != unit.spatial["revision"] or query.map.sha256 != unit.map_hash
        or len(query.settings_sha256) != 32 or query.configuration_revision < 1
        or not 0 < len(query.graph_utf8) <= 65536 or len(query.candidates) > 128
        or len(query.closed_edges) > 512 or utc(query.as_of_utc) > now
        or (now - utc(query.as_of_utc)).total_seconds() > 15):
        raise SafetyError("routing_pin_or_profile")
    spatial = unit.spatial
    if [v["id"] for v in spatial["parkings"]] != [parking]:
        raise SafetyError("routing_parking_scope")
    graph = loads(query.graph_utf8)
    validate_graph(graph, spatial)
    if len(graph["nodes"]) > 128 or len(graph["edges"]) > 512:
        raise SafetyError("routing_graph_limit")
    nodes = {n["id"]: n for n in graph["nodes"]}
    if query.start_node not in nodes or nodes[query.start_node]["kind"] != "entrance":
        raise SafetyError("routing_start")
    areas = {a["id"]: a for a in spatial["areas"]}
    frames = {f["id"]: f for f in spatial["frames"]}
    if not (query.local_guidance and graph["weight_units"] == "relative") and any(frames[areas[n["area_id"]]["frame_id"]]["kind"] not in {"metric", "geographic"} for n in nodes.values()):
        return p.RoutingResult(status="missing_calibration")
    if not set(query.closed_edges) <= {e["id"] for e in graph["edges"]}:
        raise SafetyError("routing_closures")
    # A copy, never mutate an Engine runtime map/graph or infer a connection.
    graph = {**graph, "edges": [e for e in graph["edges"] if e["id"] not in query.closed_edges]}
    rows = []
    seen = set()
    for c in query.candidates:
        if c.slot_id in seen or c.trust_mode not in {"qualified", "demonstration"}:
            raise SafetyError("routing_candidates")
        seen.add(c.slot_id)
        expiry = utc(c.valid_until_utc)
        if expiry <= now:
            continue
        row = dict(parking_id=parking, slot_id=c.slot_id, state="unknown", confirmed_available=False, valid_until=None)
        if c.trust_mode == "qualified":
            row.update(state="free", confirmed_available=True, valid_until=c.valid_until_utc)
        else:
            row["estimate"] = dict(trust_mode="demonstration", state="free", status="confirmed", valid_until=c.valid_until_utc)
        rows.append(row)
    answer = route_to_available(graph, spatial, query.start_node,
        dict(schema_version=1, map_id=spatial["id"], map_revision=spatial["revision"], as_of=query.as_of_utc, slots=rows),
        at=now, allow_demonstration=True)
    if answer["status"] != "route":
        return p.RoutingResult(status=answer["status"])
    r = answer["route"]
    return p.RoutingResult(status="route", slot_id=answer["target"]["slot_id"], trust_mode=answer["availability_trust_mode"],
        nodes=r["nodes"], edges=r["edges"], cost=r["cost"], weight_units=r["weight_units"])


async def handle(agent, command):
    import asyncio
    result = p.CommandResult(command_id=command.command_id, parking_id=command.parking_id,
        fencing_generation=command.fencing_generation, status="REJECTED")
    try:
        runner = agent.runners.get(command.parking_id)
        if (runner is None or runner.recovery_blocked or command.request or command.HasField("configuration")
            or not command.HasField("routing") or not command.command_id or len(command.command_id) > 160
            or command.installation_epoch != agent.config["installation_epoch"]
            or command.desired_revision != command.routing.settings_sha256.hex()):
            raise SafetyError("routing_scope")
        uncertainty = await asyncio.to_thread(agent.clock.uncertainty, required=True)
        remaining = utc(command.deadline_utc).timestamp() - time.time() - uncertainty / 1000
        grant = runner.publication.grant if runner.publication else None
        if not 0 < remaining <= 15 or grant is None or command.fencing_generation != grant.fencing_generation:
            raise SafetyError("routing_fence_or_deadline")
        # Pure bounded graph computation; failures never stop the CV process.
        answer = await asyncio.wait_for(asyncio.to_thread(calculate, runner.unit, command.routing, command.parking_id), remaining)
        if time.time() + uncertainty / 1000 >= utc(command.deadline_utc).timestamp():
            result.status = "EXPIRED"
        else:
            result.routing.CopyFrom(answer)
            result.status = "APPLIED"
            if result.ByteSize() > 60 * 1024:
                result.ClearField("routing")
                result.status = "FAILED"
    except (SafetyError, ValueError, KeyError, TypeError, OSError, TimeoutError):
        pass
    return result
