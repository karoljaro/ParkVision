"""Capture current bytes and validate the incremental write-ahead journal.

The scan retains one captured current, never a reconstructed intermediate state.
Offsets accelerate validation; explicit run/index and full equality certify it.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
from pathlib import Path
from datetime import datetime

from parkvision.publication import identity, validate_event
from parkvision.domain.identifiers import domain_id, read_session_id
from .files import SafetyError, read, open_read

SNAPSHOT_LIMIT = 4 * 1024**2
LINE_LIMIT = 16 * 1024**2
SCAN_BUDGET = 32 * 1024**2


def loads(raw):
    # Strict UTF-8 rather than json.loads(bytes)' UTF-16/32 auto-detection.
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise SafetyError("duplicate_key")
        return result

    def constant(_):
        raise SafetyError("nonfinite_number")

    try:
        doc = json.loads(
            raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant
        )
        stack = [(doc, 0)]
        while stack:
            item, depth = stack.pop()
            if depth > 64:
                raise SafetyError("json_depth")
            if isinstance(item, dict):
                for key, value in item.items():
                    key.encode("utf-8", "strict")
                    stack.append((value, depth + 1))
            elif isinstance(item, list):
                stack.extend((v, depth + 1) for v in item)
            elif isinstance(item, str):
                item.encode("utf-8", "strict")
            elif isinstance(item, float) and not math.isfinite(item):
                raise SafetyError("nonfinite_number")
        return doc
    except (UnicodeError, RecursionError, json.JSONDecodeError) as error:
        raise SafetyError("invalid_json") from error


def utc(value):
    if not isinstance(value, str):
        raise SafetyError("invalid_timestamp")
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError()
        return parsed
    except ValueError as error:
        raise SafetyError("invalid_timestamp") from error


def camera_session(camera, run):
    parking, cam = camera["parking_id"], camera["camera_id"]
    digest = sha256(f"{len(parking)}:{parking}{cam}".encode()).hexdigest()
    prefix = f"multi/{run}/{digest}/"
    session = camera["session_id"]
    if not isinstance(session, str) or not session.startswith(prefix):
        raise SafetyError("camera_session_scope")
    suffix = session[len(prefix) :]
    pattern = (
        r"(0|[1-9][0-9]{0,11})"
        if camera["trust_mode"] == "demonstration"
        else r"(0|[1-9][0-9]{0,11})/[0-9a-f]{32}/(0|[1-9][0-9]{0,11})"
    )
    if not re.fullmatch(pattern, suffix):
        raise SafetyError("camera_session_identity")


@dataclass(frozen=True)
class CameraPolicy:
    camera_id: str
    trust_mode: str
    source_kind: str


@dataclass(frozen=True)
class SourcePolicy:
    """Local immutable deployment policy, never inferred from source claims."""

    mode: str
    cameras: tuple[CameraPolicy, ...]
    authorities: tuple[tuple[str, str], ...]

    def validate(self, snapshot):
        if snapshot["mode"] != self.mode:
            raise SafetyError("deployment_source_mode")
        expected = {c.camera_id: c for c in self.cameras}
        actual = {c["camera_id"]: c for c in snapshot["cameras"]}
        if actual.keys() != expected.keys():
            raise SafetyError("deployment_camera_set")
        for key, camera in actual.items():
            policy = expected[key]
            if camera["trust_mode"] != policy.trust_mode:
                raise SafetyError("deployment_camera_trust")
            if policy.source_kind != ("rtsp" if self.mode == "rtsp" else "video"):
                raise SafetyError("deployment_source_kind")
        authorities = dict(self.authorities)
        for row in snapshot["slots"]:
            if row["authority_camera_id"] != authorities.get(row["slot_id"]):
                raise SafetyError("deployment_authority")


def snapshot_validate(s, spatial, policy=None):
    run, index = identity(s, allow_legacy=False)
    if s["kind"] != "parkvision_multi_camera":
        # The supervised CLI publishes multi-camera, including a one-camera unit.
        raise SafetyError("unsupported_deployment_source_kind")
    allowed = {
        "schema_version",
        "kind",
        "run_id",
        "publication",
        "mode",
        "clock_domain",
        "map_id",
        "map_revision",
        "as_of",
        "published_at",
        "slots",
        "confirmed_free",
        "cameras",
        "routing",
    }
    required = allowed - {"routing"}
    if not required <= s.keys() or s.keys() - allowed:
        raise SafetyError("snapshot_fields")
    if (
        s["map_id"] != spatial["id"]
        or type(s["map_revision"]) is not int
        or s["map_revision"] != spatial["revision"]
    ):
        raise SafetyError("map_pin_mismatch")
    if s["mode"] not in {"offline", "paced", "rtsp"} or s["clock_domain"] != (
        "controlled_replay" if s["mode"] == "offline" else "host_utc"
    ):
        raise SafetyError("source_clock")
    utc(s["as_of"])
    utc(s["published_at"])
    parking = spatial["parkings"][0]["id"]
    known = {(parking, c["camera_id"]): c for c in spatial["cameras"]}
    seen = set()
    if not isinstance(s["cameras"], list) or not 1 <= len(s["cameras"]) <= 32:
        raise SafetyError("camera_count")
    for camera in s["cameras"]:
        key = (
            domain_id(camera["parking_id"], "parking"),
            domain_id(camera["camera_id"], "camera"),
        )
        if key not in known or key in seen:
            raise SafetyError("camera_scope")
        if camera["trust_mode"] not in {"qualified", "demonstration"}:
            raise SafetyError("camera_trust")
        camera_session(camera, run)
        seen.add(key)
    if seen != set(known):
        raise SafetyError("camera_set")
    slots = {(parking, x["id"]) for x in spatial["slots"]}
    observed = set()
    if not isinstance(s["slots"], list) or len(s["slots"]) > 10000:
        raise SafetyError("slot_count")
    for row in s["slots"]:
        if not {
            "parking_id",
            "slot_id",
            "state",
            "confirmed_available",
            "valid_until",
            "authority_camera_id",
        } <= row.keys() or row.keys() - {
            "parking_id",
            "slot_id",
            "state",
            "confirmed_available",
            "valid_until",
            "authority_camera_id",
            "estimate",
        }:
            raise SafetyError("slot_fields")
        key = (
            domain_id(row["parking_id"], "parking"),
            domain_id(row["slot_id"], "slot"),
        )
        if (
            key not in slots
            or key in observed
            or row["state"] not in {"free", "occupied", "unknown"}
        ):
            raise SafetyError("slot_scope_state")
        observed.add(key)
        if type(row["confirmed_available"]) is not bool or row[
            "confirmed_available"
        ] != (row["state"] == "free"):
            raise SafetyError("qualification")
        if row["state"] != "unknown":
            utc(row["valid_until"])
            authority = row["authority_camera_id"]
            camera = next(
                (c for c in s["cameras"] if c["camera_id"] == authority), None
            )
            if camera is None or camera["trust_mode"] != "qualified":
                raise SafetyError("unqualified_authority")
            if utc(row["valid_until"]) <= utc(s["as_of"]):
                raise SafetyError("qualification_deadline")
        elif row["valid_until"] is not None:
            raise SafetyError("unknown_deadline")
        if (
            row["authority_camera_id"] is not None
            and (parking, row["authority_camera_id"]) not in known
        ):
            raise SafetyError("authority_scope")
        estimate = row.get("estimate")
        if estimate is not None:
            if (
                estimate.get("trust_mode") != "demonstration"
                or estimate.get("state") not in {"free", "occupied"}
                or estimate.get("status") not in {"confirmed", "held"}
            ):
                raise SafetyError("estimate_qualification")
            c = known.get((parking, estimate.get("camera_id")))
            if (
                c is None
                or type(estimate.get("configuration_revision")) is not int
                or estimate.get("configuration_revision") != c["configuration_revision"]
                or estimate.get("configuration_sha256") != c["configuration_sha256"]
            ):
                raise SafetyError("estimate_pin")
            matching = next(
                x for x in s["cameras"] if x["camera_id"] == estimate["camera_id"]
            )
            if estimate["session_id"] != matching["session_id"]:
                raise SafetyError("estimate_session")
            utc(estimate["valid_until"])
    if (
        observed != slots
        or type(s["confirmed_free"]) is not int
        or s["confirmed_free"] != sum(r["confirmed_available"] for r in s["slots"])
    ):
        raise SafetyError("slot_set_or_count")
    if policy is not None:
        policy.validate(s)
    return run, index


def event_validate(event, spatial, policy=None):
    item = validate_event(event, allow_legacy=False)
    snapshot_validate(event["snapshot"], spatial, policy)
    allowed = {
        "schema_version",
        "event",
        "event_index",
        "camera",
        "snapshot",
        "reason",
        "bundle_sequence",
        "source_pts_seconds",
        "source_sequence",
        "timing_seconds",
        "frame_result",
        "error",
        "detail",
    }
    if event.keys() - allowed or event["event"] not in {
        "runtime_started",
        "runtime_stopped",
        "heartbeat",
        "camera_withdrawn",
        "camera_restarted",
        "source_clock_reanchored",
        "result_discarded",
        "observation",
        "camera_error",
    }:
        raise SafetyError("journal_fields_or_event")
    keys = {(c["parking_id"], c["camera_id"]): c for c in spatial["cameras"]}
    camera = event.get("camera")
    if camera is not None and (
        not isinstance(camera, list) or len(camera) != 2 or tuple(camera) not in keys
    ):
        raise SafetyError("journal_camera_scope")
    for key in ["bundle_sequence", "source_sequence"]:
        value = event.get(key)
        if value is not None and (type(value) is not int or not 0 <= value < 2**64):
            raise SafetyError("journal_uint64")
    pts = event.get("source_pts_seconds")
    if pts is not None and (
        type(pts) not in (int, float) or not math.isfinite(pts) or pts < 0
    ):
        raise SafetyError("journal_pts")
    if event["event"] == "observation":
        if camera is None or any(
            k not in event
            for k in ["bundle_sequence", "source_sequence", "frame_result"]
        ):
            raise SafetyError("observation_context")
        frame = event["frame_result"]
        pin = keys[tuple(camera)]
        source = next(
            c for c in event["snapshot"]["cameras"] if c["camera_id"] == camera[1]
        )
        if (
            type(frame.get("configuration_revision")) is not int
            or frame.get("configuration_revision") != pin["configuration_revision"]
            or frame.get("configuration_sha256") != pin["configuration_sha256"]
            or frame.get("session_id") != source["session_id"]
            or frame.get("trust_mode") != source["trust_mode"]
        ):
            raise SafetyError("observation_pin_session")
    return item


@dataclass(frozen=True)
class Capture:
    raw: bytes
    document: dict
    event_raw: bytes
    event: dict
    previous: int | None
    gap: bool


class Reader:
    def __init__(self, path, spatial, *, policy=None, max_runs=1024):
        self.path, self.spatial = Path(path), spatial
        self.policy = policy
        self.offset = 0
        self.file_id = None
        self.anchor = b""
        self.active = None
        self.expected = 0
        self.runs = set()
        self.max_runs = max_runs
        self.pending = None
        self.match = None
        self.last = None
        self.last_digest = None
        self.tail_since = None
        self.last_progress = None
        self.confirmed_offset = 0

    def poll(self, now):
        with open_read(self.path / "events.jsonl") as stream:
            info = __import__("os").fstat(stream.fileno())
            file_id = (info.st_dev, info.st_ino)
            if self.file_id is not None and (
                file_id != self.file_id or info.st_size < self.offset
            ):
                raise SafetyError("journal_replaced_or_truncated")
            self.file_id = file_id
            if self.anchor:
                stream.seek(self.offset - len(self.anchor))
                if stream.read(len(self.anchor)) != self.anchor:
                    raise SafetyError("journal_rewritten")
            if self.pending is None:
                raw = read(self.path / "snapshot.json", SNAPSHOT_LIMIT)
                doc = loads(raw)
                target = snapshot_validate(doc, self.spatial, self.policy)
                digest = sha256(raw).digest()
                if self.last == target:
                    if digest != self.last_digest:
                        raise SafetyError("identity_reused_with_different_bytes")
                else:
                    if self.last is not None and (
                        target[0] != self.last[0] or target[1] < self.last[1]
                    ):
                        raise SafetyError("run_changed_or_current_rollback")
                    if (
                        self.last is not None
                        and target[0] == self.active
                        and target[1] < self.expected
                    ):
                        # Revisit validated write-ahead bytes that became current.
                        self.offset = self.confirmed_offset
                        self.anchor = b""
                        self.active, self.expected = self.last[0], self.last[1] + 1
                    self.pending = (raw, doc, target, digest)
                    self.last_progress = now
            stream.seek(self.offset)
            scanned = 0
            while scanned < SCAN_BUDGET:
                position = stream.tell()
                line = stream.readline(LINE_LIMIT + 1)
                if len(line) > LINE_LIMIT:
                    raise SafetyError("journal_line_limit")
                if line and not line.endswith(b"\n"):
                    if self.tail_since is None:
                        self.tail_since = now
                    if now - self.tail_since >= 1:
                        raise SafetyError("incomplete_tail_timeout")
                    break
                self.tail_since = None
                if not line:
                    break
                event = loads(line)
                item = event_validate(event, self.spatial, self.policy)
                run, index = item
                if run != self.active:
                    if (
                        run in self.runs
                        or index != 0
                        or len(self.runs) >= self.max_runs
                    ):
                        raise SafetyError("journal_run_transition")
                    self.runs.add(run)
                    self.active, self.expected = run, 0
                if index != self.expected:
                    raise SafetyError("journal_index_gap")
                self.expected += 1
                if self.pending is not None and item == self.pending[2]:
                    validate_event(event, self.pending[1], allow_legacy=False)
                    self.match = (line[:-1], event)
                    self.confirmed_offset = position + len(line)
                scanned += len(line)
                self.offset = position + len(line)
                self.anchor = line[-min(len(line), 4096) :]
            # Never certify while full new records remain unvalidated this pass.
            if scanned >= SCAN_BUDGET:
                return None
            if self.pending is not None and self.match is not None:
                raw, doc, target, digest = self.pending
                previous = self.last[1] if self.last else None
                gap = target[1] != (previous + 1 if previous is not None else 0)
                result = Capture(raw, doc, *self.match, previous, gap)
                self.last, self.last_digest = target, digest
                self.pending = self.match = None
                return result
            if self.pending is not None and now - self.last_progress >= 1:
                raise SafetyError("current_without_journal_record")
            return None
