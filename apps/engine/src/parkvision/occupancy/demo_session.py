"""Camera-local demonstration state, shared by single- and multi-source runners."""

from hashlib import sha256

from ..detection.assignment_continuity import AssignmentContinuity
from ..detection.occupancy_rules import assess_demonstration
from ..domain.temporal_occupancy import (
    SlotObservation,
    StreamKey,
    TemporalPolicy,
    disconnect,
    initial_state,
    observe_draft_slot,
    tick,
)


class DemonstrationSession:
    def __init__(self, setup, session_id, *, diagnostic_slot_ids=()):
        self.setup, self.session_id = setup, session_id
        self.policy = TemporalPolicy()
        self.diagnostic = set(diagnostic_slot_ids)
        self.states = {}
        width, height = setup.configuration.camera_image_sizes[setup.camera_id]
        self.width, self.height = width, height
        self.continuity = AssignmentContinuity(
            setup.projections,
            width,
            height,
            max_seconds=self.policy.unknown_hold_seconds,
        )

    def start(self, at):
        config = self.setup.configuration
        self.states = {
            p.parking_slot_id: initial_state(
                StreamKey(
                    config.parking.id,
                    self.setup.camera_id,
                    p.parking_slot_id,
                    config.revision,
                    self.setup.configuration_sha256,
                    self.session_id,
                ),
                at,
                trust_mode="demonstration",
            )
            for p in self.setup.projections
        }
        self.updated_at = at

    def assess(self, inference, pts):
        rows = assess_demonstration(
            self.setup.projections,
            self.width,
            self.height,
            inference.probabilities,
            inference.detections,
        )
        tracked = self.continuity.observe(
            rows,
            inference.detections,
            pts,
            (
                slot
                for slot, state in self.states.items()
                if state.estimated_state == "occupied"
            ),
        )
        for slot, index in tracked.items():
            rows[slot].update(
                raw="unknown", reason="tracked_vehicle_leaving_slot", tracked=[index]
            )
        return rows

    def apply(
        self, rows, frame, *, image_hash=None, failure=None, at=None, source_id=None
    ):
        at = at or frame.captured_at
        image_hash = image_hash or sha256(frame.image).hexdigest()
        updates = {}
        for slot, row in rows.items():
            observation = SlotObservation(
                key=self.states[slot].key,
                sequence=frame.sequence,
                captured_at=frame.captured_at,
                evaluated_at=at,
                state=row["raw"],
                unknown_reason=row["reason"],
                source_id=source_id or self.session_id,
                image_sha256=image_hash,
                view_confirmed=False,
                frame_status=failure or "observed",
                visibility="partial" if row["occluders"] else "unassessed",
            )
            update = observe_draft_slot(
                self.states[slot],
                observation,
                at,
                self.policy,
                free_veto=row["raw"] == "unknown"
                and (
                    bool(row.get("tracked"))
                    or any(
                        row[field]
                        for field in ("assigned", "competing", "uncertain", "occluders")
                    )
                ),
                withdraw_free_on_occupied=row["raw"] == "occupied"
                and bool(row["assigned"]),
            )
            if update.disposition != "accepted":
                raise ValueError("Nonmonotonic demonstration observation")
            updates[slot] = update.state
        self.states.update(updates)
        self.updated_at = at
        for slot, state in updates.items():
            rows[slot]["estimate"] = state.estimated_state
            rows[slot]["temporal"] = (
                "stable" if state.status == "confirmed" else state.status
            )

    def advance(self, at, *, disconnected=False, view_revoked=False):
        self.states.update(
            {
                slot: (
                    disconnect(state, at)
                    if disconnected or view_revoked
                    else tick(state, at, self.policy)
                )
                for slot, state in self.states.items()
            }
        )
        if disconnected or view_revoked:
            self.continuity.clear()
        self.updated_at = at
