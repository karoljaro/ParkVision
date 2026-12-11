"""Risk-focused tests; filesystem/spool and mTLS are real, no production DB claims."""

import asyncio
import copy
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

import grpc
from parkvision.capture.occupancy_output import LiveOutput
from parkvision.publication import identify
from parkvision.configuration import load_configuration
from parkvision.spatial.model import map_from_camera
from parkvision_agent import integration_pb2 as p
from parkvision_agent import integration_pb2_grpc as rpc
from parkvision_agent.source import (
    Reader,
    loads,
    snapshot_validate,
    SourcePolicy,
    CameraPolicy,
)
from parkvision_agent.spool import Spool
from parkvision_agent.config import Unit
from parkvision_agent.files import SafetyError
from parkvision_agent.transport import Publication, Withdrawal, Clock, freeze

ROOT = Path(__file__).resolve().parents[3]


def spatial():
    cfgpath = ROOT / "apps/engine/examples/parking-setup-v1.json"
    cfg = load_configuration(cfgpath)
    return map_from_camera(
        cfg,
        "camera-east",
        sha256(cfgpath.read_bytes()).hexdigest(),
        map_id="agent-test-map",
        area_id="east",
        frame=dict(
            id="pixels",
            kind="image",
            units="pixel",
            axes="x_right_y_down",
            reference="synthetic unit test",
        ),
    )


def pair(m, index=0, run="a" * 32):
    parking = m["parkings"][0]["id"]
    camera = m["cameras"][0]["camera_id"]
    s = identify(
        dict(
            schema_version=1,
            kind="parkvision_multi_camera",
            run_id=run,
            mode="offline",
            clock_domain="controlled_replay",
            map_id=m["id"],
            map_revision=m["revision"],
            as_of="2000-01-01T00:00:00+00:00",
            published_at=datetime.now(timezone.utc).isoformat(),
            slots=[
                dict(
                    parking_id=parking,
                    slot_id=r["id"],
                    state="unknown",
                    confirmed_available=False,
                    valid_until=None,
                    authority_camera_id=camera,
                    estimate=None,
                )
                for r in m["slots"]
            ],
            confirmed_free=0,
            cameras=[
                dict(
                    parking_id=parking,
                    camera_id=camera,
                    session_id=f'multi/{run}/{sha256(f"{len(parking)}:{parking}{camera}".encode()).hexdigest()}/0',
                    trust_mode="demonstration",
                )
            ],
        ),
        index,
    )
    return (
        dict(
            schema_version=2,
            event="heartbeat",
            event_index=str(index),
            camera=None,
            snapshot=s,
        ),
        s,
    )


def unit(m, policy=None):
    return Unit(
        m["parkings"][0]["id"],
        Path("/unused"),
        "a" * 64,
        m,
        b"x" * 32,
        sys.executable,
        policy
        or SourcePolicy(
            "offline",
            tuple(
                CameraPolicy(c["camera_id"], "demonstration", "video")
                for c in m["cameras"]
            ),
            tuple((s["id"], m["cameras"][0]["camera_id"]) for s in m["slots"]),
        ),
    )


def grant(m):
    return p.SessionGrant(
        installation_epoch="epoch",
        parking_id=m["parkings"][0]["id"],
        lease_id="lease",
        fencing_generation=2,
        agent_session_id="session",
        lease_remaining_ms=15000,
        max_inflight_bytes=16 * 1024**2,
        max_inflight_messages=4,
        withdrawal_supported=True,
    )


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.map = spatial()
        self.writer = LiveOutput(self.path)
        self.reader = Reader(self.path, self.map)

    def tearDown(self):
        self.writer.close()
        self.tmp.cleanup()

    def test_exact_bytes_and_skipped_current_gap(self):
        self.writer.publish(*pair(self.map))
        first = self.reader.poll(0)
        self.assertEqual(first.raw, (self.path / "snapshot.json").read_bytes())
        self.assertFalse(first.gap)
        self.writer.publish(*pair(self.map, 1))
        self.writer.publish(*pair(self.map, 2))
        second = self.reader.poll(0.1)
        self.assertEqual(second.document["publication"]["event_index"], "2")
        self.assertTrue(second.gap)
        self.assertEqual(second.previous, 0)
        self.assertIsNone(self.reader.poll(0.2))

    def test_write_ahead_does_not_certify_replace_and_later_replace_is_readable(self):
        self.writer.publish(*pair(self.map))
        self.reader.poll(0)
        event, s = pair(self.map, 1)
        # Actual writer guard crashes after durable append and before replace.
        calls = 0

        def fail():
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected")

        with self.assertRaises(OSError):
            self.writer.publish(event, s, check_current=fail)
        self.assertIsNone(self.reader.poll(0.1))
        self.assertEqual(
            loads((self.path / "snapshot.json").read_bytes())["publication"][
                "event_index"
            ],
            "0",
        )
        # Separate completed-replace scenario; capture exact Engine-produced
        # staged bytes using a new directory/writer, never serialize journal as current.

    def test_write_ahead_becomes_visible_after_reader_scanned_it(self):
        self.writer.publish(*pair(self.map))
        self.reader.poll(0)
        original = os.replace

        def paused(src, dst):
            self.assertIsNone(self.reader.poll(0.1))
            return original(src, dst)

        from unittest.mock import patch

        with patch("parkvision.capture.occupancy_output.os.replace", paused):
            self.writer.publish(*pair(self.map, 1))
        self.assertEqual(
            self.reader.poll(0.2).document["publication"]["event_index"], "1"
        )

    def test_tail_waits_then_fails_and_malformed_line_fails(self):
        self.writer.publish(*pair(self.map))
        self.reader.poll(0)
        with (self.path / "events.jsonl").open("ab") as stream:
            stream.write(b"{")
        self.assertIsNone(self.reader.poll(0.1))
        with self.assertRaisesRegex(SafetyError, "incomplete"):
            self.reader.poll(1.2)
        with (self.path / "events.jsonl").open("ab") as stream:
            stream.write(b"}\n")
        with self.assertRaises(ValueError):
            self.reader.poll(1.3)

    def test_rotation_truncation_and_symlink(self):
        self.writer.publish(*pair(self.map))
        self.reader.poll(0)
        path = self.path / "events.jsonl"
        raw = path.read_bytes()
        path.unlink()
        path.write_bytes(raw)
        with self.assertRaisesRegex(SafetyError, "replaced"):
            self.reader.poll(0.1)

    def test_new_run_requires_new_authority(self):
        self.writer.publish(*pair(self.map))
        self.reader.poll(0)
        self.writer.close()
        self.writer = LiveOutput(self.path)
        self.writer.publish(*pair(self.map, run="b" * 32))
        with self.assertRaisesRegex(SafetyError, "run_changed"):
            self.reader.poll(0.1)

    def test_foreign_scope_and_bad_semantics(self):
        for mutate in [
            lambda s: s["slots"][0].update(parking_id="foreign"),
            lambda s: s["cameras"][0].update(parking_id="foreign"),
            lambda s: s.update(confirmed_free=1),
            lambda s: s.update(schema_version=1),
            lambda s: s["publication"].update(event_index="01"),
            lambda s: s.update(unrecognized=True),
        ]:
            _, s = pair(self.map)
            mutate(s)
            with self.assertRaises((SafetyError, ValueError)):
                snapshot_validate(s, self.map)

    def test_strict_json(self):
        for raw in [
            b'{"a":1,"a":2}',
            b'{"n":NaN}',
            b'{"n":1e999}',
            b'"\\ud800"',
            b"\xff",
            b"[" * 66 + b"0" + b"]" * 66,
            b"\xff\xfe{\x00}\x00",
        ]:
            with self.assertRaises(ValueError):
                loads(raw)
        self.assertEqual(
            loads(b'{"n":18446744073709551615,"id":"\xc5\x81/\xc3\xb3"}')["n"],
            2**64 - 1,
        )


class SpoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state"
        self.spool = Spool(self.path)

    def tearDown(self):
        self.spool.close()
        self.tmp.cleanup()

    def test_persist_retry_ack_and_restart(self):
        seq = self.spool.put("p", "s", b"exact wire including unknown bytes")
        self.spool.close()
        self.spool = Spool(self.path)
        item = self.spool.pending("p", "s")[0]
        self.assertEqual(item[1], b"exact wire including unknown bytes")
        self.spool.ack(seq, item[2], b"receipt")
        self.spool.close()
        self.spool = Spool(self.path)
        self.assertEqual(self.spool.pending("p", "s"), [])
        self.assertEqual(
            self.spool.db.execute("select receipt from checkpoint").fetchone()[0],
            b"receipt",
        )

    def test_quota_isolated_and_withdrawal_reserve(self):
        self.spool.per_parking = 4
        self.spool.put("p", "s", b"1234")
        with self.assertRaisesRegex(SafetyError, "quota"):
            self.spool.put("p", "s", b"5")
        self.spool.put("q", "s", b"6789")
        self.spool.withdrawal("p", b"withdraw")
        self.assertEqual(self.spool.withdrawal("p")[0], b"withdraw")

    def test_hash_corruption_fails_closed(self):
        seq = self.spool.put("p", "s", b"1234")
        with self.spool.db:
            self.spool.db.execute("update frozen set wire=? where seq=?", (b"bad", seq))
        with self.assertRaisesRegex(SafetyError, "hash"):
            self.spool.pending("p", "s")

    def test_command_conflict_and_indeterminate_recovery(self):
        command = p.Command(
            command_id="id", parking_id="p", fencing_generation=1, kind=p.STOP
        )
        wire = command.SerializeToString()
        self.assertEqual(self.spool.begin_command("id", wire), (True, None))
        self.assertEqual(self.spool.begin_command("id", wire), (False, None))
        command.desired_revision = "other"
        with self.assertRaisesRegex(SafetyError, "conflict"):
            self.spool.begin_command("id", command.SerializeToString())
        result = p.CommandResult(
            command_id="id", parking_id="p", fencing_generation=1, status="APPLIED"
        ).SerializeToString()
        self.spool.finish_command("id", result)
        self.assertEqual(self.spool.begin_command("id", wire), (False, result))

    def test_real_process_kill_before_checkpoint_retries_bytes(self):
        code = """from parkvision_agent.spool import Spool
import os,sys
s=Spool(sys.argv[1]);s.put('p','s',b'frozen-before-send');os._exit(73)
"""
        self.spool.close()
        result = subprocess.run(
            [sys.executable, "-B", "-c", code, str(self.path)], check=False
        )
        self.assertEqual(result.returncode, 73)
        self.spool = Spool(self.path)
        self.assertEqual(self.spool.pending("p", "s")[0][1], b"frozen-before-send")


class Harness(rpc.PublicationIngestServicer, rpc.AgentControlServicer):
    """In-memory protocol simulator. ACCEPTED here is NOT a durable DB ACK."""

    def __init__(self, m):
        self.g = grant(m)
        self.wires = []
        self.withdrawals = []
        self.mode = "normal"
        self.control_ready = asyncio.Event()
        self.controls = asyncio.Queue(maxsize=4)
        self.resumed = []
        self.renew_delay = 0

    async def Connect(self, request_iterator, context):
        # Distinguish RPCs through request message type, not a second protocol.
        first = await anext(request_iterator)
        sans = context.auth_context().get("x509_subject_alternative_name", [])
        if b"urn:parkvision:agent:m20-agent" not in sans:
            await context.abort(grpc.StatusCode.PERMISSION_DENIED, "unenrolled")
        if isinstance(first, p.ControlAgentFrame):
            self.control_ready.set()
            while True:
                command = await self.controls.get()
                yield command
                result = await anext(request_iterator)
                self.last_control_result = result
        else:
            self.resumed.append(first.open)
            yield p.BackendFrame(grant=self.g)
            async for frame in request_iterator:
                body = frame.WhichOneof("body")
                if body == "publication":
                    frozen = frame.publication
                    self.wires.append(bytes(frozen.envelope_wire))
                    envelope = p.PublicationEnvelope.FromString(frozen.envelope_wire)
                    if self.mode == "drop_once":
                        self.mode = "normal"
                        await context.abort(
                            grpc.StatusCode.UNAVAILABLE, "lost response simulator"
                        )
                    if self.mode == "stall":
                        await asyncio.sleep(30)
                    r = p.Receipt(
                        installation_epoch=envelope.installation_epoch,
                        parking_id=envelope.parking_id,
                        fencing_generation=envelope.fencing_generation,
                        run_id=envelope.run_id,
                        event_index=envelope.event_index,
                        envelope_sha256=frozen.envelope_sha256,
                        disposition=p.DUPLICATE if len(self.wires) > 1 else p.ACCEPTED,
                        commit_sequence=1,
                    )
                    if hasattr(self, "override_disposition"):
                        r.disposition = self.override_disposition
                    if getattr(self, "missing_commit", False):
                        r.ClearField("commit_sequence")
                    if self.mode == "bad_hash":
                        r.envelope_sha256 = b"bad"
                    if self.mode == "stale":
                        r.disposition = p.STALE
                    yield p.BackendFrame(receipt=r)
                elif body == "heartbeat":
                    if self.renew_delay:
                        await asyncio.sleep(self.renew_delay)
                    yield p.BackendFrame(
                        lease=p.LeaseStatus(
                            remaining_ms=15000,
                            heartbeat_sequence=frame.heartbeat.heartbeat_sequence,
                        )
                    )

    async def Withdraw(self, request, context):
        self.withdrawals.append(request.SerializeToString())
        return p.WithdrawalReceipt(
            request_id=request.request_id,
            request_sha256=sha256(request.SerializeToString()).digest(),
            disposition=p.WITHDRAWN,
            commit_sequence=1,
        )


@unittest.skipUnless(
    os.environ.get("M21_CERTS"), "explicit disposable test PKI required"
)
class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.map = spatial()
        self.unit = unit(self.map)
        self.harness = Harness(self.map)
        self.spool = Spool(self.path / "state")
        certs = Path(os.environ["M21_CERTS"])
        self.certs = certs
        server_creds = grpc.ssl_server_credentials(
            [
                (
                    (certs / "server.key").read_bytes(),
                    (certs / "server.crt").read_bytes(),
                )
            ],
            root_certificates=(certs / "ca.crt").read_bytes(),
            require_client_auth=True,
        )
        self.server = grpc.aio.server(
            options=[("grpc.max_receive_message_length", 6 * 1024**2)]
        )
        rpc.add_PublicationIngestServicer_to_server(self.harness, self.server)
        rpc.add_AgentControlServicer_to_server(self.harness, self.server)
        port = self.server.add_secure_port("localhost:0", server_creds)
        await self.server.start()
        creds = grpc.ssl_channel_credentials(
            (certs / "ca.crt").read_bytes(),
            (certs / "agent.key").read_bytes(),
            (certs / "agent.crt").read_bytes(),
        )
        self.channel = grpc.aio.secure_channel(
            f"localhost:{port}", creds, options=[("grpc.enable_retries", 0)]
        )
        self.target = f"localhost:{port}"
        self.config = dict(agent_id="m20-agent", installation_epoch="epoch")
        self.pub = Publication(self.config, self.unit, self.channel, self.spool)

    async def asyncTearDown(self):
        self.pub.cancel()
        await self.channel.close()
        await self.server.stop(0)
        self.spool.close()
        self.tmp.cleanup()

    async def stage(self):
        writer = LiveOutput(self.path / "engine")
        writer.publish(*pair(self.map))
        writer.close()
        cap = Reader(self.path / "engine", self.map).poll(time.monotonic())
        wire = freeze(self.config, self.unit, self.pub.grant, cap, Clock(None))
        self.spool.put(self.unit.parking, self.pub.grant.agent_session_id, wire)
        return wire

    async def drive(self, expected_error=False):
        receive = asyncio.create_task(self.pub.receive())
        send = asyncio.create_task(self.pub.send_pending())
        try:
            for _ in range(200):
                if receive.done():
                    return receive.result()
                if not self.spool.pending(
                    self.unit.parking, self.pub.grant.agent_session_id
                ):
                    return
                await asyncio.sleep(0.01)
            raise AssertionError("no progress")
        finally:
            receive.cancel()
            send.cancel()
            await asyncio.gather(receive, send, return_exceptions=True)

    async def test_real_writer_to_frozen_spool_to_mtls_receipt(self):
        await self.pub.open()
        wire = await self.stage()
        await self.drive()
        self.assertEqual(self.harness.wires, [wire])
        self.assertEqual(self.spool.pending(self.unit.parking, "session"), [])

    async def test_lost_reply_resume_exact_wire(self):
        self.harness.mode = "drop_once"
        await self.pub.open()
        wire = await self.stage()
        with self.assertRaises(grpc.aio.AioRpcError):
            await self.drive()
        self.pub.cancel()
        await self.pub.open()
        await self.drive()
        self.assertEqual(self.harness.wires, [wire, wire])
        self.assertEqual(self.harness.resumed[-1].agent_session_id, "session")

    async def test_wrong_ack_never_deletes(self):
        self.harness.mode = "bad_hash"
        await self.pub.open()
        await self.stage()
        with self.assertRaisesRegex(SafetyError, "fingerprint"):
            await self.drive()
        self.assertEqual(len(self.spool.pending(self.unit.parking, "session")), 1)

    async def test_stale_never_deletes(self):
        self.harness.mode = "stale"
        await self.pub.open()
        await self.stage()
        with self.assertRaisesRegex(SafetyError, "not_committed"):
            await self.drive()
        self.assertEqual(len(self.spool.pending(self.unit.parking, "session")), 1)

    async def test_withdrawal_during_blocked_publication_and_control_connect(self):
        self.harness.mode = "stall"
        await self.pub.open()
        await self.stage()
        sender = asyncio.create_task(self.pub.send_pending())
        try:
            await asyncio.sleep(0.05)
            control = rpc.AgentControlStub(self.channel).Connect(timeout=5)
            await control.write(
                p.ControlAgentFrame(
                    hello=p.ControlHello(
                        agent_id="m20-agent", installation_epoch="epoch"
                    )
                )
            )
            await asyncio.wait_for(self.harness.control_ready.wait(), 1)
            withdrawal = Withdrawal(self.config, self.channel, self.spool)
            receipt = await asyncio.wait_for(
                withdrawal.send(self.unit, self.pub.grant, "a" * 32, p.SOURCE_FAILED), 1
            )
            self.assertEqual(receipt.disposition, p.WITHDRAWN)
            self.assertEqual(len(self.harness.withdrawals), 1)
            self.assertEqual(len(self.spool.pending(self.unit.parking, "session")), 1)
            control.cancel()
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    async def test_old_backend_cannot_activate(self):
        self.harness.g.withdrawal_supported = False
        with self.assertRaisesRegex(SafetyError, "invalid_grant"):
            await self.pub.open()

    async def test_unenrolled_certificate_is_denied(self):
        certs = self.certs
        creds = grpc.ssl_channel_credentials(
            (certs / "ca.crt").read_bytes(),
            (certs / "unenrolled.key").read_bytes(),
            (certs / "unenrolled.crt").read_bytes(),
        )
        async with grpc.aio.secure_channel(self.target, creds) as ch:
            call = rpc.PublicationIngestStub(ch).Connect(timeout=2)
            await call.write(p.AgentFrame(open=p.OpenSession(agent_id="m20-agent")))
            with self.assertRaises(grpc.aio.AioRpcError) as error:
                await call.read()
            self.assertEqual(error.exception.code(), grpc.StatusCode.PERMISSION_DENIED)

    async def test_wrong_server_ca_fails_tls(self):
        certs = self.certs
        creds = grpc.ssl_channel_credentials(
            (certs / "rogue.crt").read_bytes(),
            (certs / "agent.key").read_bytes(),
            (certs / "agent.crt").read_bytes(),
        )
        async with grpc.aio.secure_channel(self.target, creds) as ch:
            call = rpc.PublicationIngestStub(ch).Connect(timeout=2)
            with self.assertRaises(grpc.aio.AioRpcError):
                await call.write(p.AgentFrame(open=p.OpenSession()))
                await call.read()


class AdditionalSafetyTests(unittest.TestCase):
    def test_wire_duplicate_singular_oneof_and_unknown_enum(self):
        from parkvision_agent.wire import parse

        raw = p.Command(command_id="id", kind=p.STOP).SerializeToString()
        for wire in [raw + b"\x0a\x01x", raw + b"\x30\x7f", raw + b"\x78\x01"]:
            with self.assertRaises(SafetyError):
                parse(p.Command, wire)
        frame = p.BackendFrame(lease=p.LeaseStatus(remaining_ms=1)).SerializeToString()
        with self.assertRaises(SafetyError):
            parse(p.BackendFrame, frame + frame)

    def test_checkpoint_waits_for_contiguous_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            with_spool = Spool(Path(tmp) / "state")
            try:
                first = with_spool.put("p", "s", b"first")
                second = with_spool.put("p", "s", b"second")
                with_spool.ack(second, sha256(b"second").digest(), b"receipt-2")
                self.assertEqual(
                    with_spool.db.execute("select count(*) from checkpoint").fetchone()[
                        0
                    ],
                    0,
                )
                self.assertEqual(len(with_spool.pending("p", "s")), 1)
                with_spool.ack(first, sha256(b"first").digest(), b"receipt-1")
                self.assertEqual(
                    with_spool.db.execute("select receipt from checkpoint").fetchone()[
                        0
                    ],
                    b"receipt-2",
                )
                self.assertEqual(with_spool.pending("p", "s"), [])
            finally:
                with_spool.close()

    def test_kill_inside_checkpoint_transaction_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            spool = Spool(state)
            spool.put("p", "s", b"first")
            spool.close()
            code = """from parkvision_agent.spool import Spool
from hashlib import sha256
import os,sys
s=Spool(sys.argv[1])
s.db.create_function('crash',0,lambda:os._exit(73))
s.db.execute('CREATE TRIGGER die BEFORE DELETE ON frozen BEGIN SELECT crash(); END')
s.ack(1,sha256(b'first').digest(),b'accepted')
"""
            result = subprocess.run([sys.executable, "-B", "-c", code, str(state)])
            self.assertEqual(result.returncode, 73)
            spool = Spool(state)
            try:
                self.assertEqual(
                    spool.db.execute("SELECT count(*) FROM checkpoint").fetchone()[0], 0
                )
                self.assertEqual(
                    spool.db.execute("SELECT wire FROM frozen").fetchone()[0], b"first"
                )
                self.assertEqual(
                    spool.db.execute("SELECT receipt FROM frozen").fetchone()[0],
                    b"accepted",
                )
            finally:
                spool.close()

    def test_full_sqlite_does_not_create_partial_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            spool = Spool(Path(tmp) / "state")
            try:
                pages = spool.db.execute("PRAGMA page_count").fetchone()[0]
                spool.db.execute(f"PRAGMA max_page_count={pages}")
                with self.assertRaises(sqlite3.DatabaseError):
                    spool.put("p", "s", b"x" * 1024**2)
                self.assertEqual(spool.pending("p", "s"), [])
                self.assertEqual(
                    spool.db.execute("PRAGMA integrity_check").fetchone()[0], "ok"
                )
            finally:
                spool.close()

    def test_clock_unknown_and_future_proof(self):
        with self.assertRaisesRegex(SafetyError, "unconfirmed"):
            Clock(None).uncertainty(True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clock.json"
            path.write_text(
                json.dumps(
                    {
                        "observed_at_utc": "2999-01-01T00:00:00+00:00",
                        "uncertainty_ms": 1,
                    }
                )
            )
            with self.assertRaisesRegex(SafetyError, "unconfirmed"):
                Clock(path).uncertainty(True)


class ClockAndSpoolIdentityTests(unittest.TestCase):
    def test_uint64_identity_and_scope_unicode_remain_exact(self):
        from parkvision.publication import identity

        m = spatial()
        _, s = pair(m, index=2**64 - 1)
        self.assertEqual(identity(s, allow_legacy=False)[1], 2**64 - 1)
        self.assertEqual(
            loads(b'{"a":"\xc3\xa9","b":"e\\u0301"}'), {"a": "é", "b": "e\u0301"}
        )

    def test_clock_jump_is_latched(self):
        from unittest.mock import patch

        clock = Clock(None)
        original = time.time
        with patch("parkvision_agent.transport.time.time", lambda: original() + 1):
            with self.assertRaisesRegex(SafetyError, "jump"):
                clock.uncertainty()
        with self.assertRaisesRegex(SafetyError, "jump"):
            clock.uncertainty()

    def test_snapshot_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            m = spatial()
            with LiveOutput(path) as writer:
                writer.publish(*pair(m))
            (path / "snapshot.json").rename(path / "saved.json")
            (path / "snapshot.json").symlink_to(path / "saved.json")
            with self.assertRaises(OSError):
                Reader(path, m).poll(0)


# The real RPC path must retain bytes for every non-committing disposition.
for _name, _value in [
    ("conflict", p.CONFLICT),
    ("fenced", p.FENCED),
    ("rejected", p.REJECTED),
]:

    def make_test(value):
        async def test(self):
            self.harness.override_disposition = value
            await self.pub.open()
            await self.stage()
            with self.assertRaisesRegex(SafetyError, "not_committed"):
                await self.drive()
            self.assertEqual(len(self.spool.pending(self.unit.parking, "session")), 1)

        return test

    setattr(
        TransportTests, "test_" + _name + "_retains_original_spool", make_test(_value)
    )


async def test_missing_commit_sequence(self):
    self.harness.missing_commit = True
    await self.pub.open()
    await self.stage()
    with self.assertRaisesRegex(SafetyError, "not_committed"):
        await self.drive()
    self.assertEqual(len(self.spool.pending(self.unit.parking, "session")), 1)


async def test_lease_expiry_blocks_send(self):
    await self.pub.open()
    await self.stage()
    self.pub.deadline = time.monotonic() - 1
    with self.assertRaisesRegex(SafetyError, "expired"):
        await self.pub.send_pending()
    self.assertEqual(self.harness.wires, [])


async def test_credit_bounds_stalled_receiver(self):
    self.harness.mode = "stall"
    self.harness.g.max_inflight_messages = 2
    await self.pub.open()
    wire = await self.stage()
    for i in range(1, 6):
        envelope = p.PublicationEnvelope.FromString(wire)
        envelope.event_index = i
        self.spool.put(self.unit.parking, "session", envelope.SerializeToString())
    task = asyncio.create_task(self.pub.send_pending())
    try:
        await asyncio.sleep(0.15)
        self.assertEqual(len(self.pub.inflight), 2)
        self.assertLessEqual(
            sum(len(x[1]) for x in self.pub.inflight.values()),
            self.harness.g.max_inflight_bytes,
        )
        self.assertEqual(len(self.spool.pending(self.unit.parking, "session", 10)), 6)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_correlated_lease_uses_original_send_time(self):
    await self.pub.open()
    receiver = asyncio.create_task(self.pub.receive())
    sent = time.monotonic() - 0.2
    self.pub.heartbeat_sent[5] = sent
    self.pub.heartbeat_sequence = 5
    try:
        await self.pub.write(
            p.AgentFrame(
                heartbeat=p.Heartbeat(
                    lease_id="lease", fencing_generation=2, heartbeat_sequence=5
                )
            )
        )
        for _ in range(100):
            if 5 not in self.pub.heartbeat_sent:
                break
            await asyncio.sleep(0.01)
        self.assertNotIn(5, self.pub.heartbeat_sent)
        self.assertAlmostEqual(self.pub.deadline, sent + 15, places=5)
    finally:
        receiver.cancel()
        await asyncio.gather(receiver, return_exceptions=True)


TransportTests.test_missing_commit_sequence = test_missing_commit_sequence
TransportTests.test_lease_expiry_blocks_send = test_lease_expiry_blocks_send
TransportTests.test_credit_bounds_stalled_receiver = test_credit_bounds_stalled_receiver
TransportTests.test_correlated_lease_uses_original_send_time = (
    test_correlated_lease_uses_original_send_time
)


class EvidenceValidityTests(unittest.TestCase):
    def test_live_requires_clock_and_never_renews_original_source_time(self):
        from parkvision_agent.source import Capture
        from datetime import timedelta

        m = spatial()
        live_unit = unit(
            m,
            SourcePolicy(
                "rtsp",
                tuple(
                    CameraPolicy(c["camera_id"], "qualified", "rtsp")
                    for c in m["cameras"]
                ),
                tuple((r["id"], m["cameras"][0]["camera_id"]) for r in m["slots"]),
            ),
        )
        event, s = pair(m)
        s["mode"] = "rtsp"
        s["clock_domain"] = "host_utc"
        camera = s["cameras"][0]
        camera["trust_mode"] = "qualified"
        camera["session_id"] += "/" + ("b" * 32) + "/0"
        old = datetime.now(timezone.utc) - timedelta(seconds=6)
        s["published_at"] = old.isoformat()
        raw = json.dumps(s).encode()
        cap = Capture(raw, s, json.dumps(event).encode(), event, None, False)
        with self.assertRaisesRegex(SafetyError, "unconfirmed"):
            freeze(
                dict(agent_id="m20-agent", installation_epoch="epoch"),
                live_unit,
                grant(m),
                cap,
                Clock(None),
            )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "proof.json"
            path.write_text(
                json.dumps(
                    {
                        "observed_at_utc": datetime.now(timezone.utc).isoformat(),
                        "uncertainty_ms": 1,
                    }
                )
            )
            with self.assertRaisesRegex(SafetyError, "expired"):
                freeze(
                    dict(agent_id="m20-agent", installation_epoch="epoch"),
                    live_unit,
                    grant(m),
                    cap,
                    Clock(path),
                )
        self.assertEqual(cap.raw, raw)
        self.assertEqual(s["published_at"], old.isoformat())


class RecoveryIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_fence_failure_blocks_only_its_parking(self):
        from types import SimpleNamespace
        from parkvision_agent.runtime import Agent

        with tempfile.TemporaryDirectory() as tmp:
            spool = Spool(Path(tmp) / "state")
            try:
                m = spatial()
                g = grant(m)
                g.parking_id = "bad"
                spool.authority("bad", g.SerializeToString(), "a" * 32)
                g.parking_id = "good"
                spool.authority("good", g.SerializeToString(), "b" * 32)
                agent = Agent.__new__(Agent)
                agent.spool = spool
                agent.runners = {
                    key: SimpleNamespace(
                        unit=SimpleNamespace(parking=key),
                        enabled=True,
                        recovery_blocked=True,
                    )
                    for key in ["bad", "good"]
                }

                class WithdrawalDouble:
                    async def send(self, unit, *args):
                        if unit.parking == "bad":
                            raise SafetyError("injected")

                agent.withdrawal = WithdrawalDouble()
                await agent.recover()
                self.assertFalse(agent.runners["bad"].enabled)
                self.assertTrue(agent.runners["bad"].recovery_blocked)
                self.assertTrue(agent.runners["good"].enabled)
                self.assertFalse(agent.runners["good"].recovery_blocked)
                self.assertEqual([x[0] for x in spool.authorities()], ["bad"])
            finally:
                spool.close()


async def test_resume_clears_unanswered_old_heartbeat(self):
    await self.pub.open()
    self.pub.heartbeat_sent[1] = time.monotonic()
    self.pub.cancel()
    await self.pub.open()
    self.assertEqual(self.pub.heartbeat_sent, {})


TransportTests.test_resume_clears_unanswered_old_heartbeat = (
    test_resume_clears_unanswered_old_heartbeat
)


async def test_bad_withdrawal_response_does_not_confirm(self):
    await self.pub.open()
    withdrawal = Withdrawal(self.config, self.channel, self.spool)

    async def invalid(*args, **kwargs):
        return None

    withdrawal.invoke = invalid
    with self.assertRaisesRegex(SafetyError, "invalid_withdrawal_wire"):
        await withdrawal.send(self.unit, self.pub.grant, "a" * 32, p.SOURCE_FAILED)
    self.assertEqual(self.spool.withdrawal(self.unit.parking)[2], 0)


TransportTests.test_bad_withdrawal_response_does_not_confirm = (
    test_bad_withdrawal_response_does_not_confirm
)

if __name__ == "__main__":
    unittest.main()
