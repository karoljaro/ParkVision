"""Conservative multi-camera foundation, without overlap fusion or a scheduler."""

from dataclasses import dataclass
from threading import Lock

from ..domain.temporal_occupancy import StreamKey, TemporalPolicy, estimate_valid_until
from ..spatial.model import validate_map
from .assets import file_hash
from .models import load_models


class SharedModels:
    """Share weights while serializing device work; temporal state stays outside."""

    def __init__(self, models, *, execution_lock=None):
        self._models = models
        self._lock = execution_lock if execution_lock is not None else Lock()

    def __getattr__(self, name):
        return getattr(self._models, name)

    def predict_frame(self, frame, projections, *, timings=None):
        with self._lock:
            return self._models.predict_frame(frame, projections, timings=timings)

    def predict(self, *args, **kwargs):
        with self._lock:
            return self._models.predict(*args, **kwargs)


class ModelPool:
    def __init__(self, loader=load_models, *, execution_locks=None):
        self._loader, self._models, self._lock = loader, {}, Lock()
        self._execution_locks, self._execution_guard = execution_locks or ({}, Lock())

    def fork(self):
        """Use the same loader with independent weight storage for comparisons."""
        return ModelPool(
            self._loader, execution_locks=(self._execution_locks, self._execution_guard)
        )

    def get(self, assets, *, backend, device):
        key = (file_hash(assets), backend, device)
        with self._lock:
            if key not in self._models:
                loaded = self._loader(assets, device=device, model=backend)
                selected_device = getattr(loaded, "device", device)
                execution_lock = None
                if selected_device.startswith("cuda"):
                    with self._execution_guard:
                        execution_lock = self._execution_locks.setdefault(
                            selected_device, Lock()
                        )
                self._models[key] = SharedModels(loaded, execution_lock=execution_lock)
            return self._models[key]


@dataclass(frozen=True, slots=True)
class CameraStream:
    parking_id: str
    camera_id: str
    configuration_revision: int
    configuration_sha256: str
    session_id: str

    def __post_init__(self):
        StreamKey(
            self.parking_id,
            self.camera_id,
            "camera-stream",
            self.configuration_revision,
            self.configuration_sha256,
            self.session_id,
        )

    def matches(self, key):
        return all(
            getattr(self, f) == getattr(key, f) for f in self.__dataclass_fields__
        )


class AvailabilityRegistry:
    """One explicitly assigned authority per physical slot, with independent loss.

    This consumes qualified temporal states. It cannot qualify a view, approve
    geometry, promote a demonstration or switch authority to an overlapping
    camera. Existing single-camera LiveSession gates remain unchanged.
    """

    def __init__(
        self, spatial_map, authorities, *, policy=None, clock_domain="host_utc"
    ):
        validate_map(spatial_map)
        if clock_domain not in {"host_utc", "controlled_replay"}:
            raise ValueError("Explicit clock domain required")
        self.map_id, self.map_revision = spatial_map["id"], spatial_map["revision"]
        self.clock_domain = clock_domain
        self.slots = {(s["parking_id"], s["id"]) for s in spatial_map["slots"]}
        coverage = {
            (c["parking_id"], c["camera_id"]): {p["slot_id"] for p in c["projections"]}
            for c in spatial_map["cameras"]
        }
        if not set(authorities) <= self.slots or any(
            slot not in coverage.get((parking, camera), set())
            for (parking, slot), camera in authorities.items()
        ):
            raise ValueError(
                "Authority must reference a configured physical projection"
            )
        self.authorities = dict(authorities)
        self.policy = policy or TemporalPolicy()
        self._configurations = {
            (c["parking_id"], c["camera_id"]): (
                c["configuration_revision"],
                c["configuration_sha256"],
            )
            for c in spatial_map["cameras"]
        }
        self._streams, self._rows, self._last = {}, {}, {}
        self._bundle_sequences, self._watermarks = {}, {}
        self._clock = None

    def begin_stream(self, stream):
        camera = stream.parking_id, stream.camera_id
        if self._configurations.get(camera) != (
            stream.configuration_revision,
            stream.configuration_sha256,
        ):
            raise ValueError("Stream geometry does not match map camera revision")
        # A caller registers the newly started session explicitly. Old session
        # results cannot silently reactivate themselves after a restart.
        self.invalidate(*camera)
        self._streams[camera] = stream

    def invalidate(self, parking_id, camera_id):
        camera = parking_id, camera_id
        self._streams.pop(camera, None)
        self._last.pop(camera, None)
        self._bundle_sequences.pop(camera, None)
        self._watermarks.pop(camera, None)
        self._rows = {
            k: v for k, v in self._rows.items() if (k[0], v[0].key.camera_id) != camera
        }

    def observe(
        self, stream, states, *, bundle_sequence, view_status, view_valid_until, at
    ):
        """Apply a complete camera contribution in dispatch order.

        Assign bundle_sequence before starting work, including empty/revocation
        bundles. Receipt time cannot establish causality between delayed jobs.
        """
        camera = stream.parking_id, stream.camera_id
        if at.utcoffset() is None or self._streams.get(camera) != stream:
            raise ValueError("Inactive camera session or invalid clock")
        if self._clock is not None and at < self._clock:
            raise ValueError("Coordinator clock went backwards")
        if (
            type(bundle_sequence) is not int
            or bundle_sequence < 0
            or bundle_sequence <= self._bundle_sequences.get(camera, -1)
        ):
            raise ValueError("Out-of-order camera bundle")
        if camera in self._last and at < self._last[camera]:
            raise ValueError("Camera receipt clock went backwards")
        states = tuple(states)
        if len({s.key.slot_id for s in states}) != len(states) or any(
            (
                not stream.matches(s.key)
                or s.updated_at > at
                or (s.key.parking_id, s.key.slot_id) not in self.slots
            )
            for s in states
        ):
            raise ValueError("Bundle mixes camera sessions or future evidence")
        if view_valid_until is not None and view_valid_until.utcoffset() is None:
            raise ValueError("View validity requires an aware timestamp")
        watermarks = dict(self._watermarks.get(camera, {}))
        # Inspect the PREVIOUS view before replacing its deadline. This must
        # also work when nobody polled snapshot during the validity gap.
        # Keep the transition local until the whole bundle passes validation.
        for (parking, slot), (previous_state, _, previous_until) in self._rows.items():
            if (
                (parking, previous_state.key.camera_id) == camera
                and previous_until is not None
                and at >= previous_until
                and slot in watermarks
            ):
                sequence, updated, _ = watermarks[slot]
                watermarks[slot] = (sequence, updated, True)
        next_watermarks = {
            slot: (seq, updated, True) for slot, (seq, updated, _) in watermarks.items()
        }
        for state in states:
            slot = state.key.slot_id
            sequence = state.last_observation.sequence if state.last_observation else -1
            previous = watermarks.get(slot)
            if previous is not None and (
                sequence < previous[0]
                or state.updated_at < previous[1]
                or (
                    previous[2]
                    and sequence <= previous[0]
                    and state.status == "confirmed"
                )
            ):
                raise ValueError("Regressing temporal evidence")
            withdrawn = (
                state.status != "confirmed"
                or state.trust_mode != "qualified"
                or view_status != "verified"
                or view_valid_until is None
                or at >= view_valid_until
            )
            # A withdrawn confirmation needs a genuinely newer observation,
            # even if a later job carries a fresh receipt/update timestamp.
            blocked = withdrawn or (
                previous is not None and previous[2] and sequence <= previous[0]
            )
            next_watermarks[slot] = (sequence, state.updated_at, blocked)
        # Replace the entire camera contribution, including formerly seen slots
        # omitted from a partial bundle. Partial coverage is never counted free.
        self._rows = {
            k: v for k, v in self._rows.items() if (k[0], v[0].key.camera_id) != camera
        }
        self._last[camera] = at
        self._bundle_sequences[camera] = bundle_sequence
        self._watermarks[camera] = next_watermarks
        self._clock = at
        for state in states:
            physical = state.key.parking_id, state.key.slot_id
            if self.authorities.get(physical) == stream.camera_id:
                self._rows[physical] = state, view_status, view_valid_until

    def snapshot(self, at, *, include_estimates=False):
        if at.utcoffset() is None:
            raise ValueError("Snapshot clock requires a timezone")
        if self._clock is not None and at < self._clock:
            raise ValueError("Coordinator clock went backwards")
        self._clock = at
        rows = []
        for physical in sorted(self.slots):
            state = "unknown"
            evidence = self._rows.get(physical)
            expiry = None
            if evidence is not None:
                temporal, view_status, view_until = evidence
                if (
                    temporal.trust_mode == "qualified"
                    and temporal.status == "confirmed"
                    and temporal.updated_at <= at
                    and view_status == "verified"
                    and view_until is not None
                    and at < view_until
                ):
                    expires = estimate_valid_until(temporal, self.policy)
                    if expires is not None and at < expires:
                        state, expiry = (
                            temporal.estimated_state,
                            min(expires, view_until).isoformat(),
                        )
            rows.append(
                {
                    "parking_id": physical[0],
                    "slot_id": physical[1],
                    "state": state,
                    "confirmed_available": state == "free",
                    "valid_until": expiry,
                    "authority_camera_id": self.authorities.get(physical),
                }
            )
        if include_estimates:
            for row in rows:
                evidence = self._rows.get((row["parking_id"], row["slot_id"]))
                row["estimate"] = None
                if evidence is not None:
                    temporal = evidence[0]
                    until = estimate_valid_until(temporal, self.policy)
                    if (
                        temporal.trust_mode == "demonstration"
                        and temporal.updated_at <= at
                        and until is not None
                        and at < until
                        and temporal.status in {"confirmed", "held"}
                    ):
                        identity = temporal.key
                        row["estimate"] = {
                            "state": temporal.estimated_state,
                            "status": temporal.status,
                            "trust_mode": "demonstration",
                            "valid_until": until.isoformat(),
                            "camera_id": identity.camera_id,
                            "session_id": identity.session_id,
                            "configuration_revision": identity.configuration_revision,
                            "configuration_sha256": identity.configuration_sha256,
                        }
        return {
            "schema_version": 1,
            "map_id": self.map_id,
            "map_revision": self.map_revision,
            "clock_domain": self.clock_domain,
            "as_of": at.isoformat(),
            "slots": rows,
            "confirmed_free": sum(r["confirmed_available"] for r in rows),
        }
