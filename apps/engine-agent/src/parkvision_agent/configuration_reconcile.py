"""Typed immutable geometry packages; source credentials/executables stay local."""

from dataclasses import replace
from hashlib import sha256
import asyncio
import copy
import json
from pathlib import Path

from . import integration_pb2 as p
from .config import load_unit
from .files import SafetyError, read
from .artifact_cache import locked_cache
from .source import loads
from .wire import parse

LIMIT = 16 * 1024**2


async def download(channel, target):
    invoke = channel.unary_unary(
        "/parkvision.integration.v1.AgentControl/GetConfigurationArtifact",
        request_serializer=p.ConfigurationArtifactRequest.SerializeToString,
        response_deserializer=lambda raw: parse(p.ConfigurationArtifactChunk, raw),
    )
    if len(target.package_sha256) != 32:
        raise SafetyError("configuration_package_pin")
    raw, total = bytearray(), None
    while total is None or len(raw) < total:
        chunk = await invoke(p.ConfigurationArtifactRequest(
            deployment_id=target.deployment_id,
            package_sha256=target.package_sha256, offset=len(raw)), timeout=5)
        if (chunk.package_sha256 != target.package_sha256 or chunk.offset != len(raw)
            or not 0 < chunk.total_bytes <= LIMIT or not 0 < len(chunk.data) <= 32768
            or total is not None and total != chunk.total_bytes
            or len(raw) + len(chunk.data) > chunk.total_bytes):
            raise SafetyError("configuration_chunk_binding")
        total = chunk.total_bytes
        raw.extend(chunk.data)
    if sha256(raw).digest() != target.package_sha256:
        raise SafetyError("configuration_package_pin")
    return parse(p.ConfigurationPackage, bytes(raw), limit=LIMIT)


def install(state, profile, package, command):
    """Use only the original local profile as the source/trust ceiling."""
    profile.verify()
    base = loads(read(profile.manifest, 1024**2))
    if (package.schema_version != 1
        or package.source_profile_sha256.hex() != profile.manifest_hash
        or package.mode != base["mode"]
        or sha256(package.map_utf8).digest() != package.map.sha256):
        raise SafetyError("configuration_profile_pin")
    spatial = loads(package.map_utf8)
    if (package.map.id, package.map.revision) != (spatial["id"], spatial["revision"]):
        raise SafetyError("configuration_map_pin")
    def absolute_pins(value):
        if isinstance(value, dict):
            if "path" in value and "sha256" in value:
                value["path"] = str((profile.manifest.parent / value["path"]).absolute())
            for item in value.values():
                absolute_pins(item)
        elif isinstance(value, list):
            for item in value:
                absolute_pins(item)
    absolute_pins(base)
    local = {c["camera_id"]: c for c in base["cameras"]}
    cameras = {}
    for c in package.cameras:
        key = c.camera.camera_id
        if (c.camera.parking_id != profile.parking or key not in local or key in cameras
            or c.configuration.id != key or c.configuration_kind not in {"approved", "labelme"}
            or c.trust_mode not in {"qualified", "demonstration"}
            or c.trust_mode == "qualified" and local[key]["trust_mode"] != "qualified"
            or c.trust_mode == "qualified" and c.configuration_kind != "approved"
            or sha256(c.configuration_utf8).digest() != c.configuration.sha256):
            raise SafetyError("configuration_camera_scope")
        pin = next((x for x in spatial["cameras"] if x["camera_id"] == key), None)
        if pin is None or (pin["configuration_revision"], pin["configuration_sha256"]) != (c.configuration.revision, c.configuration.sha256.hex()):
            raise SafetyError("configuration_camera_pin")
        cameras[key] = c
    if not cameras or set(cameras) != {c["camera_id"] for c in spatial["cameras"]}:
        raise SafetyError("configuration_camera_set")
    expected_class = p.LIVE if package.mode == "rtsp" and all(c.trust_mode == "qualified" for c in cameras.values()) else p.DEMONSTRATION if any(c.trust_mode == "demonstration" for c in cameras.values()) else p.REPLAY
    if package.source_class != expected_class:
        raise SafetyError("configuration_source_class")
    slots = [s.slot_id for s in package.authorities]
    if len(set(slots)) != len(slots) or set(slots) != {s["id"] for s in spatial["slots"]}:
        raise SafetyError("configuration_slot_set")
    for s in package.authorities:
        if s.camera_id and (s.camera_id not in cameras or not any(x["slot_id"] == s.slot_id for x in next(c for c in spatial["cameras"] if c["camera_id"] == s.camera_id)["projections"])):
            raise SafetyError("configuration_authority_projection")

    with locked_cache(state, command.configuration.package_sha256) as cache:
        put = cache.plan
        manifest = copy.deepcopy(base)
        manifest["map"] = put("map.json", package.map_utf8)
        manifest["cameras"] = []
        for index, key in enumerate(sorted(cameras)):
            c = cameras[key]
            row = copy.deepcopy(local[key])
            if c.configuration_kind == "labelme":
                annotation = loads(c.configuration_utf8)
                image = annotation.get("imagePath", "")
                reference = local[key].get("reference")
                if reference is None:
                    raise SafetyError("configuration_reference_missing")
                if Path(image).is_absolute():
                    if image != reference["path"]:
                        raise SafetyError("configuration_reference_scope")
                else:
                    if not image or Path(image).name != image or image in {".", "..", "configuration.json"} or "\\" in image or len(image.encode()) > 255:
                        raise SafetyError("configuration_reference_scope")
                    image_raw = read(reference["path"], 8 * 1024**2)
                    if sha256(image_raw).hexdigest() != reference["sha256"]:
                        raise SafetyError("configuration_reference_pin")
                    row["reference"] = put(f"camera-{index}/" + image, image_raw)
            row["configuration"] = {**put(f"camera-{index}/configuration.json", c.configuration_utf8), "kind": c.configuration_kind}
            row["trust_mode"] = c.trust_mode
            row["coverage_slot_ids"] = [x["slot_id"] for x in next(x for x in spatial["cameras"] if x["camera_id"] == key)["projections"]]
            if c.configuration.sha256.hex() != local[key]["configuration"]["sha256"]:
                # A reference bound to old geometry cannot qualify a new revision.
                # Engine may start without it and remains unverified for live availability.
                row.pop("integrity_reference", None)
            manifest["cameras"].append(row)
        manifest["authorities"] = [{"parking_id": profile.parking, "slot_id": s.slot_id, "camera_id": s.camera_id} for s in package.authorities if s.camera_id]
        raw = json.dumps(manifest, separators=(",", ":"), ensure_ascii=False).encode()
        pin = put("manifest.json", raw)
        cache.commit()
        # Full existing Agent and Engine validators apply to the synthesized manifest.
        unit = load_unit({"parking_id": profile.parking, "manifest": pin, "engine_python": profile.engine_python})
        return replace(unit, deployment_id=command.configuration.deployment_id,
                       package_sha256=command.configuration.package_sha256,
                       deployment_generation=command.fencing_generation)


async def apply(agent, runner, command):
    if (not command.HasField("configuration") or command.configuration.configuration_revision == 0
        or command.desired_revision != command.configuration.package_sha256.hex()):
        raise SafetyError("configuration_target_binding")
    package = await download(agent.control_channel, command.configuration)
    unit = await asyncio.to_thread(install, agent.config["state"], agent.profiles[command.parking_id], package, command)
    await runner.command(p.STOP, command.fencing_generation)
    runner.unit = runner.supervisor.unit = unit
    runner.reset.clear()
    await runner.command(p.START, command.fencing_generation)
    while True:
        runner.activation_guard()
        publication = runner.publication
        if publication is not None and publication.committed_envelope is not None:
            e = publication.committed_envelope
            return p.ObservedConfiguration(
                deployment_id=unit.deployment_id, package_sha256=unit.package_sha256,
                manifest_sha256=bytes.fromhex(unit.manifest_hash),
                configuration_revision=command.configuration.configuration_revision,
                map=e.map, cameras=e.cameras, agent_session_id=e.agent_session_id,
                run_id=e.run_id, commit_sequence=publication.committed_sequence)
        await asyncio.sleep(0.02)
