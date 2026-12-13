"""grpc.aio transport, exact frozen retries and independent safety control."""

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import time
import uuid
import grpc
from . import integration_pb2 as p
from . import integration_pb2_grpc as rpc
from .files import SafetyError, read
from .source import loads, utc, snapshot_validate
from .wire import parse

MESSAGE_LIMIT = 6 * 1024**2


def channels(config):
    credentials = grpc.ssl_channel_credentials(
        read(config["ca"], 65536),
        read(config["private_key"], 65536),
        read(config["certificate"], 65536),
    )
    options = [
        ("grpc.max_send_message_length", MESSAGE_LIMIT),
        ("grpc.max_receive_message_length", 256 * 1024),
        ("grpc.enable_retries", 0),
    ]
    # Separate HTTP/2 channels: stalled publication writes cannot consume the
    # safety/control connection's flow-control windows.
    return tuple(
        grpc.aio.secure_channel(config["target"], credentials, options=options)
        for _ in range(2)
    )


class Clock:
    def __init__(self, proof):
        self.proof = proof
        self.utc0 = time.time()
        self.mono0 = time.monotonic()
        self.failed = False

    def uncertainty(self, required=False):
        drift = abs((time.time() - self.utc0) - (time.monotonic() - self.mono0))
        self.failed |= drift > 0.250
        if self.failed:
            raise SafetyError("clock_jump")
        if self.proof is None:
            if required:
                raise SafetyError("clock_unconfirmed")
            return None
        doc = loads(read(self.proof, 4096))
        observed = utc(doc["observed_at_utc"]).timestamp()
        bound = doc["uncertainty_ms"]
        if (
            type(bound) is not int
            or not 0 <= bound <= 250
            or not 0 <= time.time() - observed < 10
        ):
            raise SafetyError("clock_unconfirmed")
        return bound


def freeze(config, unit, grant, capture, clock):
    s = capture.document
    if unit.policy is None:
        raise SafetyError("deployment_policy_missing")
    snapshot_validate(s, unit.spatial, unit.policy)
    live = unit.policy.mode == "rtsp" and all(
        c.trust_mode == "qualified" for c in unit.policy.cameras
    )
    uncertainty = clock.uncertainty(required=live)
    if live:
        age = (
            datetime.now(timezone.utc).timestamp() - utc(s["published_at"]).timestamp()
        )
        if age < -(uncertainty / 1000) or age + uncertainty / 1000 >= 5:
            raise SafetyError("source_expired_or_future")
    envelope = p.PublicationEnvelope(
        envelope_version=1,
        installation_epoch=config["installation_epoch"],
        agent_id=config["agent_id"],
        parking_id=unit.parking,
        fencing_generation=grant.fencing_generation,
        lease_id=grant.lease_id,
        agent_session_id=grant.agent_session_id,
        run_id=s["run_id"],
        event_index=int(s["publication"]["event_index"]),
        snapshot_utf8=capture.raw,
        snapshot_sha256=sha256(capture.raw).digest(),
        forwarded_at_utc=datetime.now(timezone.utc).isoformat(),
        source_class=(
            p.LIVE
            if live
            else (
                p.DEMONSTRATION
                if any(c.trust_mode == "demonstration" for c in unit.policy.cameras)
                else p.REPLAY
            )
        ),
        source_kind=s["kind"],
        map=p.Pin(
            id=unit.spatial["id"],
            revision=unit.spatial["revision"],
            sha256=unit.map_hash,
        ),
    )
    if uncertainty is not None:
        envelope.clock_uncertainty_ms = uncertainty
    for camera in sorted(s["cameras"], key=lambda c: (c["parking_id"], c["camera_id"])):
        pin = next(
            c for c in unit.spatial["cameras"] if c["camera_id"] == camera["camera_id"]
        )
        envelope.cameras.add(
            camera=p.CameraKey(parking_id=unit.parking, camera_id=camera["camera_id"]),
            session_id=camera["session_id"],
            configuration=p.Pin(
                id=camera["camera_id"],
                revision=pin["configuration_revision"],
                sha256=bytes.fromhex(pin["configuration_sha256"]),
            ),
        )
    event = capture.event
    source = envelope.source_event
    source.event_type = event["event"]
    source.journal_record_sha256 = sha256(capture.event_raw).digest()
    if event.get("camera") is not None:
        if (
            not isinstance(event["camera"], list)
            or len(event["camera"]) != 2
            or tuple(event["camera"])
            not in {(c.camera.parking_id, c.camera.camera_id) for c in envelope.cameras}
        ):
            raise SafetyError("event_camera_scope")
        source.camera.CopyFrom(
            p.CameraKey(parking_id=event["camera"][0], camera_id=event["camera"][1])
        )
    for field in ["bundle_sequence", "source_sequence", "source_pts_seconds"]:
        if event.get(field) is not None:
            setattr(source, field, event[field])
    if capture.previous is not None:
        envelope.previous_observed_index = capture.previous
    if capture.gap:
        envelope.history_gap.before_index = envelope.event_index
        envelope.history_gap.reason = "uncaptured_intermediate_snapshots"
        if capture.previous is not None:
            envelope.history_gap.after_index = capture.previous
    wire = envelope.SerializeToString()
    if len(wire) > MESSAGE_LIMIT - 128 or len(wire) - len(capture.raw) > 65536:
        raise SafetyError("envelope_size")
    return wire


class Publication:
    def __init__(
        self, config, unit, channel, spool, *, clock=None, activation_guard=None
    ):
        self.config, self.unit, self.channel, self.spool = config, unit, channel, spool
        self.clock = clock or Clock(config.get("clock_proof"))
        self.activation_guard = activation_guard
        self.grant = None
        self.deadline = 0
        self.call = None
        self.inflight = {}
        self.received_run = None
        self.received_index = -1
        self.committed_envelope = None
        self.committed_sequence = None
        self.write_lock = asyncio.Lock()
        self.heartbeat_sequence = 0
        self.run_id = ""
        self.heartbeat_sent = {}

    async def open(self):
        self.call = self.channel.stream_stream(
            "/parkvision.integration.v1.PublicationIngest/Connect",
            request_serializer=p.AgentFrame.SerializeToString,
            response_deserializer=lambda raw: parse(p.BackendFrame, raw),
        )(timeout=1800)
        old = self.grant
        opening = p.OpenSession(
            agent_id=self.config["agent_id"],
            parking_id=self.unit.parking,
            installation_epoch=self.config["installation_epoch"],
            transport_version=1,
            deployment_id=self.unit.deployment_id,
            package_sha256=self.unit.package_sha256,
            deployment_generation=self.unit.deployment_generation,
        )
        if old is not None:
            if time.monotonic() >= self.deadline:
                raise SafetyError("lease_expired")
            opening.agent_session_id = old.agent_session_id
            opening.lease_id = old.lease_id
            opening.fencing_generation = old.fencing_generation
        sent = time.monotonic()
        await asyncio.wait_for(self.call.write(p.AgentFrame(open=opening)), 5)
        frame = await asyncio.wait_for(self.call.read(), 5)
        if not isinstance(frame, p.BackendFrame) or frame.WhichOneof("body") != "grant":
            raise SafetyError("missing_grant")
        g = frame.grant
        if (
            g.installation_epoch != opening.installation_epoch
            or g.parking_id != opening.parking_id
            or not g.lease_id
            or not g.agent_session_id
            or not g.withdrawal_supported
            or not 1 <= g.lease_remaining_ms <= 15000
            or not g.max_inflight_bytes
            or not g.max_inflight_messages
        ):
            raise SafetyError("invalid_grant")
        if old is not None and (
            g.lease_id,
            g.agent_session_id,
            g.fencing_generation,
        ) != (old.lease_id, old.agent_session_id, old.fencing_generation):
            raise SafetyError("resume_fence_changed")
        self.grant = g
        self.deadline = (
            min(self.deadline, sent + g.lease_remaining_ms / 1000)
            if old
            else sent + g.lease_remaining_ms / 1000
        )
        if time.monotonic() >= self.deadline:
            raise SafetyError("grant_arrived_after_expiry")
        self.inflight.clear()
        self.received_run = None
        self.received_index = -1
        self.committed_envelope = None
        self.committed_sequence = None
        self.heartbeat_sent.clear()
        return g

    async def write(self, frame):
        async with self.write_lock:
            await asyncio.wait_for(self.call.write(frame), 5)

    async def receive(self):
        while True:
            frame = await self.call.read()
            if frame is grpc.aio.EOF:
                raise ConnectionError("publication_eof")
            if not isinstance(frame, p.BackendFrame):
                raise SafetyError("invalid_backend_wire")
            body = frame.WhichOneof("body")
            if body == "lease":
                status = frame.lease
                # Conservative: renew only against the most recent locally sent
                # heartbeat, never receive time. No outstanding heartbeat => error.
                if (
                    status.fenced
                    or not status.HasField("heartbeat_sequence")
                    or status.heartbeat_sequence not in self.heartbeat_sent
                    or not 1 <= status.remaining_ms <= 15000
                ):
                    raise SafetyError("invalid_lease_status")
                if time.monotonic() >= self.deadline:
                    raise SafetyError("late_lease_status")
                self.deadline = (
                    self.heartbeat_sent.pop(status.heartbeat_sequence)
                    + status.remaining_ms / 1000
                )
            elif body == "receipt":
                receipt = frame.receipt
                key = (receipt.run_id, receipt.event_index)
                item = self.inflight.get(key)
                if item is None:
                    raise SafetyError("unsolicited_receipt")
                seq, wire, digest, sent = item
                envelope = await asyncio.to_thread(
                    p.PublicationEnvelope.FromString, wire
                )
                if (
                    receipt.installation_epoch,
                    receipt.parking_id,
                    receipt.fencing_generation,
                    receipt.envelope_sha256,
                ) != (
                    envelope.installation_epoch,
                    envelope.parking_id,
                    envelope.fencing_generation,
                    digest,
                ):
                    raise SafetyError("receipt_scope_or_fingerprint")
                if receipt.disposition not in (
                    p.ACCEPTED,
                    p.DUPLICATE,
                ) or not receipt.HasField("commit_sequence"):
                    # STALE/FENCED/CONFLICT/REJECTED retain all bytes. No local
                    # checkpoint is advanced. Recovery needs a fresh grant/run.
                    raise SafetyError("receipt_not_committed")
                # Publish a bounded in-memory receipt watermark before the
                # fsync await. send_pending may still hold a pre-ACK query result.
                # This is not a durable checkpoint; open() clears it on reconnect.
                if self.received_run != receipt.run_id:
                    self.received_run, self.received_index = receipt.run_id, -1
                self.received_index = max(self.received_index, receipt.event_index)
                await asyncio.to_thread(
                    self.spool.ack, seq, digest, receipt.SerializeToString()
                )
                self.committed_envelope = envelope
                self.committed_sequence = receipt.commit_sequence
                del self.inflight[key]
            else:
                raise SafetyError("unexpected_backend_frame")

    def _receipt_received(self, envelope):
        return envelope.run_id == self.received_run and envelope.event_index <= self.received_index

    async def send_pending(self):
        while True:
            if time.monotonic() >= self.deadline:
                raise SafetyError("lease_expired")
            if any(time.monotonic() - item[3] >= 5 for item in self.inflight.values()):
                raise ConnectionError("receipt_timeout")
            rows = await asyncio.to_thread(
                self.spool.pending, self.unit.parking, self.grant.agent_session_id
            )
            for seq, wire, digest in rows:
                e = await asyncio.to_thread(p.PublicationEnvelope.FromString, wire)
                if self._receipt_received(e):
                    continue
                key = (e.run_id, e.event_index)
                if key in self.inflight:
                    continue
                if e.source_class == p.LIVE:

                    def check_age():
                        source = loads(e.snapshot_utf8)
                        uncertainty = self.clock.uncertainty(required=True)
                        age = time.time() - utc(source["published_at"]).timestamp()
                        if age < -uncertainty / 1000 or age + uncertainty / 1000 >= 5:
                            raise SafetyError("queued_live_source_expired")

                    try:
                        await asyncio.to_thread(check_age)
                    except SafetyError:
                        # The validated receipt may arrive while validation is
                        # off-thread. An acknowledged row no longer needs age or
                        # activation checks, even if its cached source expired.
                        if self._receipt_received(e):
                            continue
                        raise
                    if self._receipt_received(e):
                        continue
                if (
                    e.installation_epoch != self.config["installation_epoch"]
                    or e.fencing_generation != self.grant.fencing_generation
                    or e.lease_id != self.grant.lease_id
                ):
                    raise SafetyError("spool_old_authority")
                if len(wire) > min(16 * 1024**2, self.grant.max_inflight_bytes):
                    raise SafetyError("insufficient_credit")
                if len(self.inflight) >= min(
                    4, self.grant.max_inflight_messages
                ) or sum(len(i[1]) for i in self.inflight.values()) + len(wire) > min(
                    16 * 1024**2, self.grant.max_inflight_bytes
                ):
                    break
                if self.activation_guard is not None:
                    self.activation_guard()
                # No await between this check and claiming the in-flight key.
                # A stale query must not re-send a row removed by receive().
                if self._receipt_received(e):
                    continue
                self.inflight[key] = (seq, wire, digest, time.monotonic())
                await self.write(
                    p.AgentFrame(
                        publication=p.FrozenPublication(
                            envelope_wire=wire, envelope_sha256=digest
                        )
                    )
                )
            await asyncio.sleep(0.02)

    async def heartbeat(self):
        while True:
            await asyncio.sleep(3)
            if time.monotonic() >= self.deadline:
                raise SafetyError("lease_expired")
            if self.heartbeat_sent:
                continue
            self.heartbeat_sequence += 1
            self.last_heartbeat = time.monotonic()
            self.heartbeat_sent[self.heartbeat_sequence] = self.last_heartbeat
            await self.write(
                p.AgentFrame(
                    heartbeat=p.Heartbeat(
                        lease_id=self.grant.lease_id,
                        fencing_generation=self.grant.fencing_generation,
                        run_id=self.run_id,
                        heartbeat_sequence=self.heartbeat_sequence,
                    )
                )
            )

    def cancel(self):
        if self.call is not None:
            self.call.cancel()


class Withdrawal:
    def __init__(self, config, channel, spool):
        self.config, self.spool = config, spool
        # Identity serialization: transmit exact persisted request bytes.
        self.invoke = channel.unary_unary(
            "/parkvision.integration.v1.AgentControl/Withdraw",
            request_serializer=lambda wire: wire,
            response_deserializer=lambda raw: parse(p.WithdrawalReceipt, raw),
        )

    async def send(self, unit, grant, run_id, reason):
        request = p.WithdrawRequest(
            request_id=uuid.uuid4().hex,
            agent_id=self.config["agent_id"],
            installation_epoch=grant.installation_epoch,
            parking_id=unit.parking,
            fencing_generation=grant.fencing_generation,
            lease_id=grant.lease_id,
            agent_session_id=grant.agent_session_id,
            run_id=run_id,
            reason=reason,
        )
        wire = request.SerializeToString()
        try:
            old = await asyncio.to_thread(self.spool.withdrawal, unit.parking)
        except (OSError, __import__("sqlite3").Error):
            old = None
        if old:
            prior = p.WithdrawRequest.FromString(old[0])
            if (
                prior.installation_epoch,
                prior.lease_id,
                prior.agent_session_id,
                prior.fencing_generation,
                prior.run_id,
            ) == (
                request.installation_epoch,
                request.lease_id,
                request.agent_session_id,
                request.fencing_generation,
                request.run_id,
            ):
                return await self.retry(unit.parking, old[0])
        # If local storage is unavailable, safety delivery still uses the reserved
        # control connection; no publication is sent or restarted afterwards.
        persisted = True
        try:
            await asyncio.to_thread(self.spool.withdrawal, unit.parking, wire)
        except (OSError, __import__("sqlite3").Error):
            persisted = False
        return await self.retry(unit.parking, wire, persisted=persisted)

    async def retry(self, parking, wire, *, persisted=True):
        request = p.WithdrawRequest.FromString(wire)
        digest = sha256(wire).digest()
        for attempt in range(3):
            try:
                receipt = await self.invoke(wire, timeout=2)
                if not isinstance(receipt, p.WithdrawalReceipt):
                    raise SafetyError("invalid_withdrawal_wire")
                if (
                    receipt.request_id != request.request_id
                    or receipt.request_sha256 != digest
                    or receipt.disposition
                    not in (p.WITHDRAWN, p.ALREADY_WITHDRAWN, p.TARGET_FENCED)
                    or not receipt.HasField("commit_sequence")
                ):
                    raise SafetyError("invalid_withdrawal_receipt")
                if persisted:
                    await asyncio.to_thread(
                        self.spool.confirm_withdrawal, parking, digest
                    )
                return receipt
            except grpc.aio.AioRpcError:
                if attempt == 2:
                    raise SafetyError("withdrawal_unconfirmed")
                await asyncio.sleep(0.1 * (2**attempt))
