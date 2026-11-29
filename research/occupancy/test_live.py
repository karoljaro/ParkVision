from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import numpy as np
import pytest

from research.occupancy import live, replay
from research.occupancy.live_output import LiveOutput
from research.occupancy.models import CONVNEXT_SHA256, SLOT_SHA256
from research.occupancy.observe import ObservationSetup

from apps.dashboard.state import current_status, read_history, read_snapshot, snapshot
from parkvision.occupancy.inference import InferenceResult
from parkvision.occupancy.observe import ObservationRequest, evaluate_frame

from parkvision.capture.camera_integrity import IntegrityResult
from parkvision.capture.frame import Frame
from parkvision.capture.occupancy_source import FrameEvent

CONFIGURATION = (
    Path(__file__).resolve().parents[2] / "apps/engine/examples/parking-setup-v1.json"
)
ANCHOR = datetime(2020, 1, 1, tzinfo=timezone.utc)


def at(seconds):
    return ANCHOR + timedelta(seconds=seconds)


def new_session(*, diagnostic=("slot-02",)):
    return live.LiveSession(
        ObservationSetup.read(CONFIGURATION, "camera-east"),
        "synthetic-parking",
        "test",
        "acpds-rcnn",
        diagnostic,
    )


class Clock:
    now = ANCHOR

    def __call__(self):
        return self.now


class Events:
    time_source = "synthetic_test_clock"

    def __init__(self, events, clock=None):
        self.events = events
        self.clock = clock
        self.closed = False

    def __iter__(self):
        for event_at, event in self.events:
            if self.clock is not None:
                self.clock.now = event_at
            yield event

    def close(self):
        self.closed = True


class FixedView:
    def check(self, image):
        code = int(image[0, 0, 0])
        status = {2: "mismatch", 3: "unverifiable"}.get(code, "verified")
        return IntegrityResult(status, status + "_fixture", "a" * 64, "b" * 64)


class Model:
    provenance = {
        "per_slot": {"sha256": SLOT_SHA256},
        "implementation": "test_mock",
        "device_selection": {
            "requested": "auto",
            "selected": "cpu",
            "reason": "fixture",
        },
    }

    def predict(self, frame, projections):
        score = 0.97 if frame.image[0, 0, 0] else 0.03
        return [score] * len(projections), []


def frame(seconds, occupied=False, *, seq=None, shape=(720, 1280, 3), skipped=0):
    return FrameEvent(
        "frame",
        Frame(
            "camera-east",
            int(seconds * 3) if seq is None else seq,
            at(seconds),
            np.full(shape, occupied, np.uint8),
        ),
        pts_seconds=seconds,
        skipped_frames=skipped,
        decode_seconds=0.0001,
    )


def execute(
    tmp_path,
    events,
    *,
    realtime=False,
    session=None,
    source=None,
    loader=Model,
    reference=FixedView(),
    view_interval=5,
    view_ttl=10,
):
    session = session or new_session()
    clock = Clock()
    source = source or Events(events, clock if realtime else None)
    directory = tmp_path / "output"
    with LiveOutput(directory) as writer:
        stats = live.run_live(
            session,
            source,
            writer,
            loader,
            source_id="test",
            video_anchor=None if realtime else ANCHOR,
            view_confirmed=True,
            integrity_reference=reference,
            view_check_interval=view_interval,
            view_valid_seconds=view_ttl,
            clock=source.clock or clock,
        )
    assert source.closed
    lines = (directory / "events.jsonl").read_text().splitlines()
    return stats, [json.loads(line) for line in lines], session


def observation_events(events):
    return [event for event in events if event["event"] == "observation"]


def counts(event):
    result = event["snapshot"]["availability_counts"]
    assert (
        sum(v for k, v in result.items() if k != "physical_total")
        == result["physical_total"]
    )
    return result


def test_occupancy_transitions_and_replay_match(tmp_path):
    events = [
        (at(i), frame(i, occupied=(i < 3 or i >= 6), skipped=2 * bool(i)))
        for i in range(9)
    ] + [(at(9), FrameEvent("eof"))]
    stats, logged, _ = execute(tmp_path, events)
    observations = observation_events(logged)
    assert counts(logged[0])["unknown"] == 1
    assert counts(observations[2])["confirmed_occupied"] == 1
    assert counts(observations[5])["confirmed_free"] == 1
    assert counts(observations[6])["held"] == 1
    assert counts(observations[6])["confirmed_free"] == 0
    assert observations[6]["snapshot"]["slots"][0]["estimated_state"] == "free"
    assert observations[5]["snapshot"]["slots"][1]["diagnostic_only"]
    assert not observations[5]["snapshot"]["slots"][1]["confirmed_available"]
    assert counts(observations[8])["confirmed_occupied"] == 1
    assert stats["skipped_frames"] == 16 and stats["processed_frames"] == 9
    assert logged[-1]["snapshot"]["source"]["health"] == "eof"
    assert counts(logged[-1])["unknown"] == 1

    manifest_events = []
    for i, event in enumerate(observations):
        path = tmp_path / f"observation-{i}.json"
        path.write_text(json.dumps(event["observation"]))
        manifest_events.append({"observation": path.name})
    manifest_events.append({"disconnect_at": logged[-1]["snapshot"]["updated_at"]})
    manifest_path = tmp_path / "replay.json"
    manifest_path.write_text(
        json.dumps({"schema_version": 1, "events": manifest_events})
    )
    outcome = replay.replay(manifest_path, "slot-01")
    for result, actual in zip(
        outcome["snapshots"], [*observations, logged[-1]], strict=True
    ):
        out = actual["snapshot"]["slots"][0]
        expected = result["temporal"]
        assert (
            out["estimated_state"],
            out["temporal_status"],
            out["temporal_reason"],
        ) == (expected["estimated_state"], expected["status"], expected["reason"])


def test_silence_expiry_and_session_reset_on_reconnect(tmp_path):
    events = [(at(i), frame(i)) for i in range(3)] + [
        (at(2.5), FrameEvent("heartbeat")),
        (at(4), FrameEvent("heartbeat")),
        (at(5), FrameEvent("heartbeat")),
        (at(7), FrameEvent("heartbeat")),
        (at(7.5), FrameEvent("disconnected", reason="signal_lost")),
        *[(at(i), frame(i, seq=i - 8)) for i in range(8, 11)],
    ]
    _, logged, _ = execute(tmp_path, events, realtime=True)
    hb = [e for e in logged if e["event"] == "heartbeat"]
    assert [e["snapshot"]["slots"][0]["temporal_status"] for e in hb] == [
        "held",
        "unknown",
        "stale",
    ]
    loss = next(e for e in logged if e["event"] == "source_lost")
    reset = next(e for e in logged if e["event"] == "source_recovered")
    assert counts(loss)["unknown"] == counts(reset)["unknown"] == 1
    assert loss["snapshot"]["session_id"] != reset["snapshot"]["session_id"]
    obs = observation_events(logged)
    assert [counts(e)["confirmed_free"] for e in obs] == [0, 0, 1, 0, 0, 1]
    timing = obs[0]["snapshot"]["frame_timing"]
    assert timing["received_at"] == at(0).isoformat()
    assert timing["exposure_at"] is None
    assert timing["received_at"] <= timing["inference_started_at"]
    assert timing["inference_started_at"] <= timing["inference_finished_at"]


def test_resolution_mismatch_invalidates_current_view(tmp_path):
    events = [(at(i), frame(i)) for i in range(3)] + [
        (at(3), frame(3, shape=(360, 640, 3))),
        (at(4), frame(4)),
    ]
    _, logged, _ = execute(tmp_path, events)
    obs = observation_events(logged)
    assert counts(obs[2])["confirmed_free"] == 1
    assert obs[3]["observation"]["status"] == "dimension_mismatch"
    assert obs[3]["snapshot"]["camera_integrity"]["status"] == "mismatch"
    assert obs[4]["observation"]["status"] == "observed"
    assert obs[4]["snapshot"]["camera_integrity"]["status"] == "verified"
    assert obs[2]["snapshot"]["session_id"] != obs[4]["snapshot"]["session_id"]
    assert counts(obs[3])["unknown"] == counts(obs[4])["unknown"] == 1


def test_model_finishes_too_late_for_live_frame(tmp_path):
    clock = Clock()
    source = Events([(at(0), frame(0))], clock)

    class SlowModel(Model):
        def predict(self, frame, projections):
            clock.now = at(5)
            return super().predict(frame, projections)

    _, logged, _ = execute(tmp_path, [], source=source, realtime=True, loader=SlowModel)
    observation = observation_events(logged)[0]
    assert observation["observation"]["captured_at"] == at(0).isoformat()
    assert observation["observation"]["evaluated_at"] == at(5).isoformat()
    assert observation["observation"]["status"] == "stale_frame"
    assert counts(observation)["stale"] == 1


def test_previous_rtsp_generation_is_discarded_after_inference(tmp_path):
    class Connection(Events):
        current = True

        def is_current(self, event):
            return self.current

    source = Connection([(at(0), frame(0))], Clock())

    class DisconnectedModel(Model):
        def predict(self, frame, projections):
            source.current = False
            return super().predict(frame, projections)

    stats, logged, _ = execute(
        tmp_path, [], source=source, realtime=True, loader=DisconnectedModel
    )
    assert not observation_events(logged)
    assert stats["discarded_frames"] == 1
    lost = next(e for e in logged if e["event"] == "source_lost")
    assert (
        lost["snapshot"]["source"]["reason"]
        == "discarded_observation_from_interrupted_source"
    )
    assert counts(lost)["unknown"] == 1


def test_nonmonotonic_capture_fails_closed(tmp_path):
    events = [(at(i), frame(i)) for i in range(3)] + [(at(2), frame(2, seq=10))]
    stats, logged, _ = execute(tmp_path, events)
    rejection = next(e for e in logged if e["event"] == "frame_rejected")
    assert counts(rejection)["unknown"] == 1
    assert stats["discarded_frames"] == 1


@pytest.mark.parametrize(
    "mismatch", ["backend", "checkpoint", "configuration", "session"]
)
def test_changed_identity_does_not_mutate_temporal_state(tmp_path, mismatch):
    session = new_session()
    session.start(at(0))
    request = ObservationRequest(
        session.session_id, 0, at(0), at(0), 10, True, session.backend, "test", None
    )
    evaluation = evaluate_frame(session.setup, request, frame(0).frame.image, Model)
    before = session.states.copy()
    if mismatch == "backend":
        evaluation = replace(
            evaluation, request=replace(request, model="convnext-roi4")
        )
    elif mismatch == "checkpoint":
        evaluation = replace(evaluation, models={"per_slot": {"sha256": "a" * 64}})
    elif mismatch == "configuration":
        evaluation = replace(
            evaluation, setup=replace(session.setup, configuration_sha256="a" * 64)
        )
    else:
        evaluation = replace(
            evaluation, request=replace(request, session_id="previous-session")
        )
    with pytest.raises(ValueError, match="Mixed|pinned"):
        session.apply(evaluation, at(0), 0)
    assert session.states == before


def test_requires_approved_geometry_and_expected_camera_and_parking(tmp_path):
    with pytest.raises(ValueError, match="Unknown camera"):
        ObservationSetup.read(CONFIGURATION, "missing-camera")
    setup = ObservationSetup.read(CONFIGURATION, "camera-east")
    with pytest.raises(ValueError, match="parking ID"):
        live.LiveSession(setup, "elsewhere", "test", "acpds-rcnn")
    draft = json.loads(CONFIGURATION.read_text())
    draft["approved_by"] = None
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    with pytest.raises(ValueError, match="approved_by"):
        ObservationSetup.read(path, "camera-east")


def test_restart_overwrites_prior_confirmed_snapshot_before_loading_models(tmp_path):
    _, logged, _ = execute(tmp_path, [(at(i), frame(i)) for i in range(3)])
    latest_confirmed = observation_events(logged)[-1]
    folder = tmp_path / "output"
    # Model an abrupt old-process exit while its last publication was confirmed.
    with LiveOutput(folder) as writer:
        writer.publish(latest_confirmed, latest_confirmed["snapshot"])

    def start_model():
        snapshot = json.loads((folder / "snapshot.json").read_text())
        assert snapshot["availability_counts"]["confirmed_free"] == 0
        assert snapshot["availability_counts"]["unknown"] == 1
        assert snapshot["session_id"] != latest_confirmed["snapshot"]["session_id"]
        return Model()

    _, result, _ = execute(tmp_path, [(at(0), FrameEvent("eof"))], loader=start_model)
    assert len([item for item in result if item["event"] == "session_started"]) == 2


def test_interruption_during_model_load_publishes_stopped(tmp_path):
    def interrupted():
        raise KeyboardInterrupt

    stats, events, _ = execute(tmp_path, [], loader=interrupted)
    assert stats["model_load_seconds"] is None and stats["processed_frames"] == 0
    assert [event["event"] for event in events] == ["session_started", "stopped"]
    assert counts(events[-1])["unknown"] == 1


def test_video_decode_error_is_not_eof_and_clears_availability(tmp_path):
    events = [(at(i), frame(i)) for i in range(3)]
    events.append((at(3), FrameEvent("disconnected", reason="video_decode_failed")))
    with pytest.raises(RuntimeError, match="video_decode_failed"):
        execute(tmp_path, events)
    disk = json.loads((tmp_path / "output" / "snapshot.json").read_text())
    assert disk["source"]["health"] == "error"
    assert disk["source"]["reason"] == "video_decode_failed"
    assert disk["availability_counts"]["confirmed_free"] == 0


def test_external_view_mismatch_revokes_confirmation(tmp_path):
    session = new_session()
    source = Events([(at(i), frame(i)) for i in range(4)])
    directory = tmp_path / "output"
    with LiveOutput(directory) as writer:
        live.run_live(
            session,
            source,
            writer,
            Model,
            source_id="test",
            video_anchor=ANCHOR,
            view_confirmed=True,
            integrity_reference=FixedView(),
            view_check=lambda candidate: candidate.sequence < 9,
        )
    events = [
        json.loads(x) for x in (directory / "events.jsonl").read_text().splitlines()
    ]
    before, after = observation_events(events)[-2:]
    assert counts(before)["confirmed_free"] == 1
    assert after["observation"]["status"] == "view_unverified"
    assert counts(after)["unknown"] == 1


def test_convnext_backend_is_pinned_through_the_live_path(tmp_path):
    class ConvNeXt(Model):
        provenance = {"per_slot": {"sha256": CONVNEXT_SHA256}}

    setup = ObservationSetup.read(CONFIGURATION, "camera-east")
    session = live.LiveSession(setup, "synthetic-parking", "conv", "convnext-roi4")
    _, events, _ = execute(
        tmp_path, [(at(0), frame(0))], session=session, loader=ConvNeXt
    )
    sample = observation_events(events)[0]
    assert sample["observation"]["provenance"]["selected_model"] == "convnext-roi4"
    assert sample["snapshot"]["model"]["checkpoint_sha256"] == CONVNEXT_SHA256


def test_reference_is_required_even_with_operator_cli_flag(tmp_path):
    class ForbiddenInference(Model):
        def predict(self, frame, projections):
            pytest.fail("Model must not run without camera evidence")

    _, logged, _ = execute(
        tmp_path,
        [(at(i), frame(i)) for i in range(3)],
        reference=None,
        loader=ForbiddenInference,
    )
    for event in observation_events(logged):
        assert counts(event)["unknown"] == 1
        assert event["observation"]["status"] == "view_unverified"
        assert event["snapshot"]["camera_integrity"]["reason"] == "reference_required"
        assert event["snapshot"]["frame_timing"]["inference_started_at"] is None
        assert event["snapshot"]["frame_timing"]["inference_finished_at"] is None


@pytest.mark.parametrize("code,status", [(2, "mismatch"), (3, "unverifiable")])
def test_periodic_bad_view_with_same_resolution_revokes_and_resets(
    tmp_path, code, status
):
    bad = frame(3)
    bad.frame.image[0, 0, 0] = code
    events = (
        [(at(i), frame(i)) for i in range(3)]
        + [(at(3), bad)]
        + [(at(i), frame(i)) for i in range(4, 7)]
    )
    _, logged, _ = execute(tmp_path, events, view_interval=1, view_ttl=4)
    obs = observation_events(logged)
    assert [counts(e)["confirmed_free"] for e in obs] == [0, 0, 1, 0, 0, 0, 1]
    assert obs[3]["snapshot"]["camera_integrity"]["status"] == status
    assert obs[3]["observation"]["status"] == "view_unverified"
    assert obs[3]["snapshot"]["slots"][0]["slot_id"] == "slot-01"
    assert obs[2]["snapshot"]["session_id"] != obs[4]["snapshot"]["session_id"]
    assert obs[2]["snapshot"]["model"]["device"]["selected"] == "cpu"


def test_proof_expires_without_frames_and_prior_snapshot_has_deadline(tmp_path):
    events = [(at(i), frame(i)) for i in range(3)] + [
        (at(4), FrameEvent("heartbeat")),
        *[(at(i), frame(i)) for i in range(5, 8)],
    ]
    _, logged, _ = execute(
        tmp_path, events, realtime=True, view_interval=2.5, view_ttl=4
    )
    observations = observation_events(logged)
    prior = observations[2]["snapshot"]
    assert prior["availability_counts"]["confirmed_free"] == 1
    assert prior["slots"][0]["confirmed_evidence_expires_at"] == at(4).isoformat()
    expired = next(row for row in logged if row["event"] == "view_expired")
    assert (
        expired["snapshot"]["camera_integrity"]["reason"] == "view_verification_expired"
    )
    assert counts(expired)["unknown"] == 1
    assert [counts(row)["confirmed_free"] for row in observations[3:]] == [0, 0, 1]
    assert prior["session_id"] != observations[3]["snapshot"]["session_id"]


def test_expired_view_discards_in_flight_inference(tmp_path):
    clock = Clock()
    source = Events([(at(i), frame(i)) for i in range(4)], clock)

    class SlowModel(Model):
        def predict(self, frame, projections):
            if frame.sequence == 9:
                clock.now = at(4)
            return super().predict(frame, projections)

    _, logged, _ = execute(
        tmp_path,
        [],
        realtime=True,
        source=source,
        loader=SlowModel,
        view_interval=3.5,
        view_ttl=4,
    )
    last = observation_events(logged)[-1]
    assert last["observation"]["status"] == "view_unverified"
    assert counts(last)["unknown"] == 1


@pytest.mark.parametrize("requested", ["night+test", "ą" * 120 + "/" + "x" * 84])
def test_ids_round_trip_from_approved_configuration_through_history(
    tmp_path, requested
):
    document = json.loads(CONFIGURATION.read_bytes())
    old = "slot-01"
    slot_id = "ą+ /" + "b" * 156
    assert len(slot_id) == 160
    for row in document["slots"]:
        if row["id"] == old:
            row["id"] = slot_id
    for projection in document["projections"]:
        if projection["parking_slot_id"] == old:
            projection["parking_slot_id"] = slot_id
    path = tmp_path / "approved.json"
    path.write_text(json.dumps(document))
    setup = ObservationSetup.read(path, "camera-east")

    def session():
        return live.LiveSession(
            setup, "synthetic-parking", requested, "acpds-rcnn", ("slot-02",)
        )

    first = session()
    execute(tmp_path, [(at(i), frame(i)) for i in range(3)], session=first)
    second = session()
    execute(tmp_path, [(at(0), frame(0))], session=second)
    assert second.run_id != first.run_id
    directory = tmp_path / "output"
    active = read_snapshot(directory / "snapshot.json")
    assert active["session_id"] == f"{requested}/{second.run_id}/0"
    assert active["slots"][0]["slot_id"] == slot_id
    history = read_history(directory / "events.jsonl", 50)["events"]
    assert {entry["run_id"] for entry in history} == {first.run_id, second.run_id}
    assert any(row["slot_id"] == slot_id for entry in history for row in entry["slots"])


@pytest.mark.parametrize(
    "name", ["", " x", "x\t", "x//y", "x" * 121, "x" * 120 + "/" + "y" * 85]
)
def test_rejects_invalid_session_id_before_run(name):
    with pytest.raises(ValueError, match="Requested session ID"):
        live.LiveSession(new_session().setup, "synthetic-parking", name, "acpds-rcnn")


def test_live_session_rejects_second_run_without_touching_state_or_output(tmp_path):
    session = new_session()
    execute(tmp_path, [(at(0), frame(0))], session=session)
    state = session.states.copy()
    previous = (session.session_id, session.last_sequence, session.updated_at)
    directory = tmp_path / "output"
    journal = (directory / "events.jsonl").read_bytes()
    source = Events([(at(0), frame(0))])
    with LiveOutput(directory) as output, pytest.raises(ValueError, match="single-use"):
        live.run_live(
            session,
            source,
            output,
            Model,
            source_id="new-source",
            video_anchor=ANCHOR,
            view_confirmed=True,
        )
    assert previous == (session.session_id, session.last_sequence, session.updated_at)
    assert session.states == state
    assert not source.closed
    assert (directory / "events.jsonl").read_bytes() == journal


@pytest.mark.parametrize(
    "fails, reference, expected",
    [
        (set(), FixedView(), "success"),
        ({0}, FixedView(), "success"),
        ({0, 3}, FixedView(), "failed"),
        (set(), None, "diagnostic"),
    ],
)
def test_source_eof_and_analysis_have_independent_outcomes(
    tmp_path, fails, reference, expected
):
    class SometimesBroken(Model):
        def predict(self, frame, projections):
            if frame.sequence in fails:
                raise RuntimeError("controlled model failure")
            return super().predict(frame, projections)

    events = [(at(i), frame(i)) for i in range(2)] + [(at(2), FrameEvent("eof"))]
    stats, logged, _ = execute(
        tmp_path, events, loader=SometimesBroken, reference=reference
    )
    assert stats["source_status"] == "eof"
    assert stats["analysis_status"] == expected
    assert stats["inference_attempts"] == (0 if reference is None else 2)
    assert stats["successful_inferences"] == stats["inference_attempts"] - len(fails)
    assert stats["inference_errors"] == len(fails)
    assert stats["observations_skipped_by_gates"] == (2 if reference is None else 0)
    final = logged[-1]
    assert final["event"] == "eof"
    assert final["snapshot"]["source"]["analysis_status"] == expected
    assert counts(final)["confirmed_free"] == 0


def test_reordered_typed_roi_scores_and_held_deadline_reach_reader(tmp_path):
    class Reordered(Model):
        def predict_frame(self, frame, projections, *, timings=None):
            return InferenceResult(
                {"slot-02": 0.99, "slot-01": 0.01 if frame.sequence < 9 else 0.5},
                (),
            )

    _, logged, _ = execute(
        tmp_path,
        [(at(i), frame(i)) for i in range(4)],
        realtime=True,
        loader=Reordered,
    )
    evaluated = observation_events(logged)
    rows = evaluated[2]["observation"]["observations"]
    assert [(row["slot_id"], row["state"]) for row in rows] == [
        ("slot-01", "free"),
        ("slot-02", "occupied"),
    ]
    result = evaluated[3]["snapshot"]
    assert result["slots"][0]["temporal_status"] == "held"
    assert result["slots"][0]["estimate_valid_until"] == at(6).isoformat()
    data = snapshot(result)
    just_before = current_status(data, at(5.999999))
    assert just_before["slots"][0]["effective_status"] == "held"
    at_boundary = current_status(data, at(6))
    assert at_boundary["slots"][0]["effective_status"] == "stale"
    assert at_boundary["availability_counts"]["confirmed_free"] == 0
