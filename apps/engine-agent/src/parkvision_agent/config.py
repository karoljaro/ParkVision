"""Immutable local deployments. Remote commands select a pin, never a path."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
from parkvision.domain.identifiers import domain_id
from parkvision.spatial.model import validate_map
from .source import loads, SourcePolicy, CameraPolicy
from parkvision.configuration import load_configuration
from .files import read, SafetyError


def pin(record):
    if set(record) != {"path", "sha256"}:
        raise SafetyError("pin_fields")
    path = Path(record["path"])
    if not path.is_absolute():
        raise SafetyError("absolute_pinned_path_required")
    raw = read(path, 8 * 1024**2)
    if sha256(raw).hexdigest() != record["sha256"]:
        raise SafetyError("pin_mismatch")
    return path, raw


@dataclass(frozen=True)
class Unit:
    parking: str
    manifest: Path
    manifest_hash: str
    spatial: dict
    map_hash: bytes
    engine_python: str
    policy: SourcePolicy | None = None

    def verify(self):
        if self.policy is None:
            raise SafetyError("deployment_policy_missing")
        if sha256(read(self.manifest, 1024**2)).hexdigest() != self.manifest_hash:
            raise SafetyError("manifest_changed")


def load(path):
    doc = loads(read(path, 1024**2))
    if set(doc) != {
        "agent_id",
        "installation_epoch",
        "target",
        "ca",
        "certificate",
        "private_key",
        "state",
        "units",
        "clock_proof",
    }:
        raise SafetyError("agent_config_fields")
    domain_id(doc["agent_id"], "agent")
    if (
        not doc["installation_epoch"]
        or not doc["target"]
        or len(doc["units"]) not in range(1, 33)
    ):
        raise SafetyError("agent_profile")
    for key in ["ca", "certificate", "private_key"]:
        p = Path(doc[key])
        read(p, 65536)
        if key == "private_key" and (
            p.stat().st_mode & 0o077 or p.stat().st_uid != os.getuid()
        ):
            raise SafetyError("private_key_permissions")
    units = []
    for row in doc["units"]:
        if set(row) != {"parking_id", "manifest", "engine_python"}:
            raise SafetyError("unit_fields")
        parking = domain_id(row["parking_id"], "parking")
        path, raw = pin(row["manifest"])
        m = loads(raw)
        if m.get("mode") not in {"offline", "paced", "rtsp"}:
            raise SafetyError("deployment_mode")
        map_path, map_raw = pin(m["map"])
        spatial = loads(map_raw)
        validate_map(spatial)
        if len(spatial["parkings"]) != 1 or spatial["parkings"][0]["id"] != parking:
            raise SafetyError("exactly_one_parking_required")
        keys = {(parking, c["camera_id"]) for c in spatial["cameras"]}
        if keys != {(parking, c["camera_id"]) for c in m["cameras"]}:
            raise SafetyError("manifest_camera_set")
        for c in m["cameras"]:
            cp, craw = pin({k: v for k, v in c["configuration"].items() if k != "kind"})
            if c.get("integrity"):
                pin(c["integrity"])
            if c["trust_mode"] not in {"qualified", "demonstration"}:
                raise SafetyError("trust_mode")
            if c["source"]["kind"] != ("rtsp" if m["mode"] == "rtsp" else "video"):
                raise SafetyError("deployment_source_kind")
            if c["trust_mode"] == "qualified" and (
                c["configuration"]["kind"] != "approved"
                or not load_configuration(cp).is_approved
            ):
                raise SafetyError("deployment_unapproved_configuration")
            spatial_camera = next(
                x for x in spatial["cameras"] if x["camera_id"] == c["camera_id"]
            )
            if spatial_camera["configuration_sha256"] != sha256(craw).hexdigest():
                raise SafetyError("configuration_map_pin")
        authorities = {}
        slots = {s["id"] for s in spatial["slots"]}
        for authority in m["authorities"]:
            slot = authority["slot_id"]
            if (
                authority["parking_id"] != parking
                or slot not in slots
                or (parking, authority["camera_id"]) not in keys
                or slot in authorities
            ):
                raise SafetyError("deployment_authority")
            authorities[slot] = authority["camera_id"]
        policy = SourcePolicy(
            m["mode"],
            tuple(
                CameraPolicy(c["camera_id"], c["trust_mode"], c["source"]["kind"])
                for c in m["cameras"]
            ),
            tuple(sorted(authorities.items())),
        )
        exe = Path(row["engine_python"])
        if not exe.is_absolute() or not exe.is_file() or not os.access(exe, os.X_OK):
            raise SafetyError("engine_interpreter")
        units.append(
            Unit(
                parking,
                path,
                sha256(raw).hexdigest(),
                spatial,
                sha256(map_raw).digest(),
                str(exe),
                policy,
            )
        )
    if len({u.parking for u in units}) != len(units):
        raise SafetyError("duplicate_parking")
    return doc, units
