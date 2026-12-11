"""Regressions for IR-M21-01..05: full runner/control paths and durable state.

The runtime tests use real processes, accepted LiveOutput, SQLite and mTLS.
The backend is an in-memory authority/ACK simulator, never production ingest.
"""

import asyncio
from contextlib import closing
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

import grpc
import test_agent as t
from parkvision_agent import integration_pb2 as p, integration_pb2_grpc as rpc
from parkvision_agent.config import Unit, load
from parkvision_agent.files import SafetyError
from parkvision_agent.runtime import UnitRunner, Agent
from parkvision_agent.source import (
    Reader,
    SourcePolicy,
    CameraPolicy,
    snapshot_validate,
    event_validate,
)
from parkvision_agent.spool import Spool
from parkvision_agent.transport import Publication, Withdrawal, Clock, freeze, channels
from parkvision_agent.supervisor import Supervisor
from parkvision.capture.occupancy_output import LiveOutput


class ProcessSupervisor:
    """Only the Engine launch seam is replaced: writer/process/files are real."""

    def __init__(self, path, spatial, delay=0):
        self.root = path
        path.mkdir(mode=0o700, parents=True)
        self.output = None
        self.process = None
        self.spatial = spatial
        self.delay = delay
        self.starts = 0
        self.stop_called = False
        self.stop_entered = asyncio.Event()
        self.stop_delay = 0

    async def start(self):
        self.starts += 1
        self.output = self.root / uuid4().hex
        payload = self.root / "input.json"
        payload.write_text(json.dumps(t.pair(self.spatial)))
        code = "from pathlib import Path;import sys,time,json;from parkvision.capture.occupancy_output import LiveOutput;time.sleep(float(sys.argv[3]));w=LiveOutput(Path(sys.argv[1]));w.publish(*json.loads(Path(sys.argv[2]).read_text()));time.sleep(60)"
        self.process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-c",
            code,
            str(self.output),
            str(payload),
            str(self.delay),
            start_new_session=True,
        )

    def alive(self):
        return self.process is not None and self.process.returncode is None

    async def stop(self):
        self.stop_called = True
        self.stop_entered.set()
        await asyncio.sleep(self.stop_delay)
        if self.alive():
            os.killpg(self.process.pid, signal.SIGTERM)
            await asyncio.wait_for(self.process.wait(), 2)


class Backend(t.Harness):
    def __init__(self, spatial):
        super().__init__(spatial)
        self.ledger = {}
        self.conflicts = []
        self.drop = False
        self.duplicate = asyncio.Event()
        self.control_attempts = 0
        self.command = None
        self.break_control = False
        self.runner = None
        self.withdraw_entered = asyncio.Event()
        self.withdraw_delay = 0

    async def Connect(self, requests, context):
        first = await anext(requests)
        if isinstance(first, p.ControlAgentFrame):
            self.control_attempts += 1
            if self.command is not None and self.control_attempts == 1:
                yield self.command
                if self.break_control:
                    await until(lambda: self.runner.supervisor.alive())
                    await context.abort(
                        grpc.StatusCode.UNAVAILABLE, "break during START"
                    )
            async for frame in requests:
                self.last_control_result = frame
            return
        self.resumed.append(first.open)
        yield p.BackendFrame(grant=self.g)
        async for frame in requests:
            if frame.WhichOneof("body") == "heartbeat":
                yield p.BackendFrame(
                    lease=p.LeaseStatus(
                        remaining_ms=15000,
                        heartbeat_sequence=frame.heartbeat.heartbeat_sequence,
                    )
                )
                continue
            wire = bytes(frame.publication.envelope_wire)
            envelope = p.PublicationEnvelope.FromString(wire)
            key = (envelope.run_id, envelope.event_index)
            digest = sha256(wire).digest()
            self.wires.append(wire)
            old = self.ledger.get(key)
            disposition = (
                p.ACCEPTED
                if old is None
                else (p.DUPLICATE if old == digest else p.CONFLICT)
            )
            if disposition == p.CONFLICT:
                self.conflicts.append(key)
            if disposition == p.DUPLICATE:
                self.duplicate.set()
            self.ledger.setdefault(key, digest)
            if self.drop:
                self.drop = False
                await context.abort(
                    grpc.StatusCode.UNAVAILABLE, "accepted in simulator; reply lost"
                )
            yield p.BackendFrame(
                receipt=p.Receipt(
                    installation_epoch=envelope.installation_epoch,
                    parking_id=envelope.parking_id,
                    fencing_generation=envelope.fencing_generation,
                    run_id=envelope.run_id,
                    event_index=envelope.event_index,
                    envelope_sha256=digest,
                    disposition=disposition,
                    commit_sequence=1,
                )
            )

    async def Withdraw(self, request, context):
        self.withdraw_entered.set()
        await asyncio.sleep(self.withdraw_delay)
        return await super().Withdraw(request, context)


async def until(predicate, timeout=5):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


@unittest.skipUnless(os.environ.get("M21_CERTS"), "fresh disposable PKI required")
class RunnerRegressions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.spatial = t.spatial()
        self.unit = t.unit(self.spatial)
        self.spool = Spool(self.root / "state")
        certs = Path(os.environ["M21_CERTS"])
        self.certs = certs
        self.backend = Backend(self.spatial)
        self.server = grpc.aio.server()
        rpc.add_PublicationIngestServicer_to_server(self.backend, self.server)
        rpc.add_AgentControlServicer_to_server(self.backend, self.server)
        creds = grpc.ssl_server_credentials(
            [
                (
                    (certs / "server.key").read_bytes(),
                    (certs / "server.crt").read_bytes(),
                )
            ],
            root_certificates=(certs / "ca.crt").read_bytes(),
            require_client_auth=True,
        )
        port = self.server.add_secure_port("localhost:0", creds)
        await self.server.start()
        self.config = dict(
            agent_id="m20-agent",
            installation_epoch="epoch",
            target=f"localhost:{port}",
            ca=str(certs / "ca.crt"),
            certificate=str(certs / "agent.crt"),
            private_key=str(certs / "agent.key"),
            state=str(self.root / "state"),
            clock_proof=None,
        )
        self.pub_channel, self.control_channel = channels(self.config)
        self.runner = UnitRunner(
            self.config,
            self.unit,
            self.pub_channel,
            Withdrawal(self.config, self.control_channel, self.spool),
            self.spool,
            Clock(None),
        )
        self.runner.supervisor = ProcessSupervisor(self.root / "writer", self.spatial)
        self.backend.runner = self.runner
        self.tasks = []

    async def asyncTearDown(self):
        self.runner.shutdown.set()
        self.runner.reset.set()
        for task in self.tasks:
            if not task.done():
                task.cancel()
        await asyncio.wait_for(asyncio.gather(*self.tasks, return_exceptions=True), 12)
        await self.runner.supervisor.stop()
        if self.runner.capture_job is not None:
            await asyncio.gather(self.runner.capture_job, return_exceptions=True)
        await self.pub_channel.close()
        await self.control_channel.close()
        await self.server.stop(0)
        self.spool.close()
        self.temp.cleanup()

    def start(self):
        task = asyncio.create_task(self.runner.run())
        self.tasks.append(task)
        return task

    def agent(self):
        proof = self.root / "clock.json"
        proof.write_text(
            json.dumps(
                dict(
                    observed_at_utc=datetime.now(timezone.utc).isoformat(),
                    uncertainty_ms=1,
                )
            )
        )
        clock = Clock(proof)
        self.runner.clock = clock
        agent = Agent.__new__(Agent)
        agent.config = self.config
        agent.spool = self.spool
        agent.clock = clock
        agent.runners = {self.unit.parking: self.runner}
        agent.command_locks = {self.unit.parking: asyncio.Lock()}
        agent.stop = asyncio.Event()
        agent.control_call = None
        agent.control_channel = self.control_channel
        return agent

    def command(self, id="start", seconds=0.6):
        return p.Command(
            command_id=id,
            parking_id=self.unit.parking,
            installation_epoch="epoch",
            fencing_generation=2,
            kind=p.START,
            desired_revision=self.unit.manifest_hash,
            deadline_utc=(
                datetime.now(timezone.utc) + timedelta(seconds=seconds)
            ).isoformat(),
        )

    async def test_ir01_full_runner_reconnect_freezes_current_once(self):
        self.backend.drop = True
        task = self.start()
        await asyncio.wait_for(self.backend.duplicate.wait(), 5)
        await until(lambda: not self.spool.pending(self.unit.parking, "session"))
        await asyncio.sleep(0.4)
        self.assertFalse(task.done())
        self.assertEqual(self.runner.phase, "running")
        self.assertTrue(self.runner.enabled)
        self.assertGreaterEqual(len(self.backend.resumed), 2)
        self.assertEqual(len(self.backend.wires), 2)
        self.assertEqual(len({sha256(w).digest() for w in self.backend.wires}), 1)
        self.assertEqual(self.backend.conflicts, [])
        envelopes = [p.PublicationEnvelope.FromString(w) for w in self.backend.wires]
        print(
            json.dumps(
                {
                    "case": "IR-M21-01",
                    "streams": len(self.backend.resumed),
                    "hashes": [sha256(w).hexdigest() for w in self.backend.wires],
                    "identity": [[e.run_id, e.event_index] for e in envelopes],
                    "forwarded_at": [e.forwarded_at_utc for e in envelopes],
                }
            )
        )
        self.assertEqual(
            self.spool.db.execute("SELECT count(*) FROM observed").fetchone()[0], 1
        )

    async def test_ir01_cancel_collector_between_read_and_commit(self):
        await self.runner.supervisor.start()
        publication = Publication(self.config, self.unit, self.pub_channel, self.spool)
        await publication.open()
        entered = threading.Event()
        release = threading.Event()
        real = self.spool.capture
        calls = []

        def delayed(*args):
            entered.set()
            if not release.wait(3):
                raise AssertionError("test barrier timed out")
            calls.append(1)
            return real(*args)

        self.spool.capture = delayed
        first = asyncio.create_task(self.runner.collect(publication))
        self.tasks.append(first)
        try:
            await until(entered.is_set)
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            second = asyncio.create_task(self.runner.collect(publication))
            self.tasks.append(second)
            release.set()
            await until(lambda: self.runner.phase == "running")
            await asyncio.sleep(0.15)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(self.spool.pending(self.unit.parking, "session")), 1)
        finally:
            release.set()
            publication.cancel()

    async def test_ir03_control_reconnect_cannot_outlive_start_deadline(self):
        self.runner.enabled = False
        self.runner.supervisor.delay = 1.3
        agent = self.agent()
        command = self.command()
        self.backend.command = command
        self.backend.break_control = True
        self.start()
        control = asyncio.create_task(agent.control())
        self.tasks.append(control)
        await until(lambda: self.backend.control_attempts >= 2)
        await until(
            lambda: self.runner.phase == "stopped"
            and self.runner.supervisor.stop_called
        )
        await asyncio.sleep(0.8)
        self.assertGreater(
            time.time(), datetime.fromisoformat(command.deadline_utc).timestamp()
        )
        self.assertFalse(self.runner.enabled)
        self.assertFalse(self.runner.supervisor.alive())
        self.assertEqual(self.backend.wires, [])
        cached = await agent.handle(command)
        self.assertEqual(cached.status, "FAILED")
        self.assertEqual(cached.command_id, command.command_id)
        self.assertEqual(self.runner.supervisor.starts, 1)
        print(
            json.dumps(
                {
                    "case": "IR-M21-03",
                    "control_streams": self.backend.control_attempts,
                    "result": cached.status,
                    "phase": self.runner.phase,
                    "engine_alive": self.runner.supervisor.alive(),
                    "publications": len(self.backend.wires),
                }
            )
        )

    async def test_ir03_deadline_is_enforced_without_disconnect(self):
        self.runner.enabled = False
        self.runner.supervisor.delay = 1.3
        agent = self.agent()
        command = self.command()
        self.start()
        result = await agent.handle(command)
        self.assertEqual(result.status, "FAILED")
        await until(lambda: self.runner.phase == "stopped")
        self.assertFalse(self.runner.supervisor.alive())
        self.assertEqual(self.backend.wires, [])

    async def test_ir03_success_before_deadline_is_durable_and_idempotent(self):
        self.runner.enabled = False
        agent = self.agent()
        command = self.command(seconds=3)
        self.start()
        result = await agent.handle(command)
        self.assertEqual(result.status, "APPLIED")
        replay = await agent.handle(command)
        self.assertEqual(replay.SerializeToString(), result.SerializeToString())
        self.assertEqual(self.runner.supervisor.starts, 1)

    async def test_ir04_repeated_cancel_during_withdrawal_stops_process(self):
        self.backend.withdraw_delay = 0.3
        task = self.start()
        await until(lambda: self.runner.phase == "running")
        self.runner.reset.set()
        await asyncio.wait_for(self.backend.withdraw_entered.wait(), 2)
        task.cancel()
        await asyncio.sleep(0.03)
        task.cancel()
        result = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 4)
        self.assertIsInstance(result[0], asyncio.CancelledError)
        self.assertTrue(self.runner.supervisor.stop_called)
        self.assertFalse(self.runner.supervisor.alive())
        self.assertEqual(self.runner.phase, "stopped")
        print(
            json.dumps(
                {
                    "case": "IR-M21-04",
                    "phase": self.runner.phase,
                    "stop_called": self.runner.supervisor.stop_called,
                    "engine_alive": self.runner.supervisor.alive(),
                }
            )
        )

    async def test_ir04_cancel_during_local_stop_does_not_skip_reap(self):
        self.runner.supervisor.stop_delay = 0.3
        task = self.start()
        await until(lambda: self.runner.phase == "running")
        self.runner.reset.set()
        await asyncio.wait_for(self.runner.supervisor.stop_entered.wait(), 2)
        task.cancel()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 4)
        self.assertFalse(self.runner.supervisor.alive())
        self.assertEqual(self.runner.phase, "stopped")


class PersistentRegressions(unittest.TestCase):
    def test_ir01_ack_delete_reopen_does_not_regenerate_envelope(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state"
            spool = Spool(path)
            source = sha256(b"source").digest()
            self.assertTrue(
                spool.capture("p", "s", "a" * 32, 0, source, lambda: b"exact original")
            )
            row = spool.pending("p", "s")[0]
            spool.ack(row[0], row[2], b"local-receipt")
            spool.close()
            spool = Spool(path)
            try:

                def forbidden():
                    raise AssertionError("envelope rebuilt")

                self.assertFalse(
                    spool.capture("p", "s", "a" * 32, 0, source, forbidden)
                )
                self.assertEqual(spool.pending("p", "s"), [])
                with self.assertRaisesRegex(SafetyError, "source_changed"):
                    spool.capture(
                        "p", "s", "a" * 32, 0, sha256(b"changed").digest(), forbidden
                    )
            finally:
                spool.close()

    def test_ir01_crash_between_frozen_insert_and_observed_commit_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state"
            code = """from parkvision_agent.spool import Spool
from hashlib import sha256
import os,sys
s=Spool(sys.argv[1]);s.db.create_function('crash',0,lambda:os._exit(73))
s.db.execute('CREATE TRIGGER die BEFORE INSERT ON observed BEGIN SELECT crash(); END')
s.capture('p','s','a'*32,0,sha256(b'source').digest(),lambda:b'original')
"""
            result = subprocess.run([sys.executable, "-B", "-c", code, str(path)])
            self.assertEqual(result.returncode, 73)
            spool = Spool(path)
            try:
                self.assertEqual(spool.pending("p", "s"), [])
                self.assertEqual(
                    spool.db.execute("SELECT count(*) FROM observed").fetchone()[0], 0
                )
            finally:
                spool.close()

    def test_ir05_one_bit_result_corruption_fails_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state"
            spool = Spool(path)
            cmd = p.Command(
                command_id="cmd-a", parking_id="p", fencing_generation=9, kind=p.STOP
            )
            spool.begin_command(cmd.command_id, cmd.SerializeToString())
            wire = p.CommandResult(
                command_id="cmd-a",
                parking_id="p",
                fencing_generation=9,
                status="APPLIED",
            ).SerializeToString()
            spool.finish_command(cmd.command_id, wire)
            with spool.db:
                spool.db.execute(
                    "UPDATE command SET result=?", (wire.replace(b"cmd-a", b"cmd-c"),)
                )
            self.assertEqual(
                spool.db.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )
            spool.close()
            broken = Spool.__new__(Spool)
            try:
                with self.assertRaisesRegex(SafetyError, "result_hash"):
                    broken.__init__(path)
            finally:
                broken.close()

    def test_ir05_valid_hash_but_foreign_result_scope_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            spool = Spool(Path(tmp) / "state")
            try:
                cmd = p.Command(
                    command_id="cmd-a",
                    parking_id="p",
                    fencing_generation=9,
                    kind=p.STOP,
                )
                request = cmd.SerializeToString()
                spool.begin_command(cmd.command_id, request)
                for field, value in [
                    ("command_id", "cmd-b"),
                    ("parking_id", "other"),
                    ("fencing_generation", 10),
                    ("status", "UNKNOWN"),
                ]:
                    result = p.CommandResult(
                        command_id="cmd-a",
                        parking_id="p",
                        fencing_generation=9,
                        status="APPLIED",
                    )
                    setattr(result, field, value)
                    with self.assertRaisesRegex(SafetyError, "scope_status"):
                        spool.finish_command(cmd.command_id, result.SerializeToString())
            finally:
                spool.close()

    def test_ir05_legacy_command_results_are_not_retroactively_trusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "state"
            root.mkdir(mode=0o700)
            with closing(sqlite3.connect(root / "spool.sqlite")) as db:
                with db:
                    db.execute(
                        "CREATE TABLE command(id TEXT PRIMARY KEY,hash BLOB NOT NULL,result BLOB)"
                    )
                    db.execute(
                        "INSERT INTO command VALUES(?,?,?)",
                        ("old", b"hash", b"possibly corrupt"),
                    )
            broken = Spool.__new__(Spool)
            try:
                with self.assertRaisesRegex(SafetyError, "unsupported_command_state"):
                    broken.__init__(root)
            finally:
                broken.close()
            with closing(sqlite3.connect(root / "spool.sqlite")) as db:
                self.assertEqual(
                    db.execute("SELECT result FROM command").fetchone()[0],
                    b"possibly corrupt",
                )


class SourcePolicyRegressions(unittest.TestCase):
    def setUp(self):
        self.map = t.spatial()
        self.unit = t.unit(self.map)

    def test_ir02_demo_manifest_policy_cannot_be_promoted_to_live(self):
        event, s = t.pair(self.map)
        s["mode"] = "rtsp"
        s["clock_domain"] = "host_utc"
        s["cameras"][0]["trust_mode"] = "qualified"
        s["cameras"][0]["session_id"] += "/" + ("b" * 32) + "/0"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with LiveOutput(root) as writer:
                writer.publish(event, s)
            with self.assertRaisesRegex(SafetyError, "deployment_source_mode"):
                Reader(root, self.map, policy=self.unit.policy).poll(time.monotonic())
            capture = SimpleNamespace(document=s, raw=json.dumps(s).encode())
            with self.assertRaisesRegex(SafetyError, "deployment_source_mode"):
                freeze({}, self.unit, t.grant(self.map), capture, Clock(None))

    def test_ir02_demo_camera_cannot_supply_qualified_rows(self):
        for state in ["free", "occupied"]:
            event, s = t.pair(self.map)
            row = s["slots"][0]
            row.update(
                state=state,
                confirmed_available=state == "free",
                valid_until="2999-01-01T00:00:00+00:00",
            )
            s["confirmed_free"] = sum(r["confirmed_available"] for r in s["slots"])
            with self.assertRaisesRegex(SafetyError, "unqualified_authority"):
                snapshot_validate(s, self.map, self.unit.policy)

    def test_ir02_qualified_row_requires_pinned_authority(self):
        event, s = t.pair(self.map)
        camera = s["cameras"][0]
        camera["trust_mode"] = "qualified"
        camera["session_id"] += "/" + ("b" * 32) + "/0"
        policy = replace(
            self.unit.policy,
            cameras=(CameraPolicy(camera["camera_id"], "qualified", "video"),),
        )
        row = s["slots"][0]
        row.update(
            state="free",
            confirmed_available=True,
            valid_until="2999-01-01T00:00:00+00:00",
            authority_camera_id=None,
        )
        s["confirmed_free"] = 1
        with self.assertRaisesRegex(SafetyError, "unqualified_authority"):
            snapshot_validate(s, self.map, policy)

    def test_ir02_boolean_revision_is_not_integer_pin(self):
        event, s = t.pair(self.map)
        camera = s["cameras"][0]
        pin = self.map["cameras"][0]
        s["slots"][0]["estimate"] = dict(
            trust_mode="demonstration",
            state="free",
            status="held",
            camera_id=camera["camera_id"],
            configuration_revision=True,
            configuration_sha256=pin["configuration_sha256"],
            session_id=camera["session_id"],
            valid_until="2999-01-01T00:00:00+00:00",
        )
        with self.assertRaisesRegex(SafetyError, "estimate_pin"):
            snapshot_validate(s, self.map, self.unit.policy)
        event, s = t.pair(self.map)
        event.update(
            event="observation",
            camera=[self.unit.parking, camera["camera_id"]],
            bundle_sequence=0,
            source_sequence=0,
            frame_result=dict(
                configuration_revision=True,
                configuration_sha256=pin["configuration_sha256"],
                session_id=camera["session_id"],
                trust_mode="demonstration",
            ),
        )
        with self.assertRaisesRegex(SafetyError, "observation_pin_session"):
            event_validate(event, self.map, self.unit.policy)

    def test_ir02_valid_qualified_replay_stays_replay(self):
        event, s = t.pair(self.map)
        camera = s["cameras"][0]
        camera["trust_mode"] = "qualified"
        camera["session_id"] += "/" + ("b" * 32) + "/0"
        policy = replace(
            self.unit.policy,
            cameras=(CameraPolicy(camera["camera_id"], "qualified", "video"),),
        )
        u = replace(self.unit, policy=policy)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with LiveOutput(root) as writer:
                writer.publish(event, s)
            capture = Reader(root, self.map, policy=policy).poll(time.monotonic())
            envelope = p.PublicationEnvelope.FromString(
                freeze(
                    dict(agent_id="m20-agent", installation_epoch="epoch"),
                    u,
                    t.grant(self.map),
                    capture,
                    Clock(None),
                )
            )
            self.assertEqual(envelope.source_class, p.REPLAY)
            self.assertEqual(envelope.snapshot_utf8, capture.raw)


class ReplayResultRegressions(unittest.IsolatedAsyncioTestCase):
    async def test_ir05_corruption_in_running_process_never_replays_applied(self):
        with tempfile.TemporaryDirectory() as tmp:
            spool = Spool(Path(tmp) / "state")
            try:
                cmd = p.Command(
                    command_id="cmd-a",
                    parking_id="p",
                    installation_epoch="epoch",
                    fencing_generation=9,
                    desired_revision="revision",
                    kind=p.STOP,
                )
                spool.begin_command(cmd.command_id, cmd.SerializeToString())
                result = p.CommandResult(
                    command_id="cmd-a",
                    parking_id="p",
                    fencing_generation=9,
                    status="APPLIED",
                ).SerializeToString()
                spool.finish_command(cmd.command_id, result)
                corrupt = result.replace(b"cmd-a", b"cmd-c")
                with spool.db:
                    spool.db.execute("UPDATE command SET result=?", (corrupt,))
                agent = Agent.__new__(Agent)
                agent.config = {"installation_epoch": "epoch"}
                agent.spool = spool
                agent.runners = {
                    "p": SimpleNamespace(
                        recovery_blocked=False,
                        unit=SimpleNamespace(manifest_hash="revision"),
                    )
                }
                reply = await agent.handle(cmd)
                self.assertEqual(
                    (
                        reply.command_id,
                        reply.parking_id,
                        reply.fencing_generation,
                        reply.status,
                    ),
                    ("cmd-a", "p", 9, "REJECTED"),
                )
                self.assertEqual(
                    spool.db.execute("SELECT result FROM command").fetchone()[0],
                    corrupt,
                )
            finally:
                spool.close()


class RealSupervisorStopTests(unittest.IsolatedAsyncioTestCase):
    async def test_ir04_stubborn_process_is_killed_and_reaped_within_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            supervisor = Supervisor(t.unit(t.spatial()), Path(tmp) / "run")
            supervisor.stop_grace_seconds = 0.1
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-B",
                "-c",
                'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);print("ready",flush=True);time.sleep(60)',
                stdout=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            supervisor.process = process
            try:
                await process.stdout.readline()
                await asyncio.wait_for(supervisor.stop(), 3)
                self.assertEqual(process.returncode, -signal.SIGKILL)
                self.assertEqual(supervisor.last_exit, -signal.SIGKILL)
                self.assertIsNone(supervisor.process)
            finally:
                if process.returncode is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    await process.wait()
