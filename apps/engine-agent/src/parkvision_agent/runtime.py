"""One fault domain per parking, independent control and bounded recovery."""

import asyncio
import contextlib
from hashlib import sha256
import json
from pathlib import Path
import random
import time
import sqlite3
from . import integration_pb2 as p
from . import integration_pb2_grpc as rpc
from .files import SafetyError
from .source import Reader, utc
from .supervisor import Supervisor
from .transport import Publication, Withdrawal, Clock, freeze, channels
from .spool import Spool
from .wire import parse
import grpc


def log(code, parking=None):
    print(
        json.dumps({"code": code, "parking_id": parking}, ensure_ascii=True), flush=True
    )


async def finish_cleanup(coro):
    """Cancellation is reported only after the bounded cleanup has completed."""
    task = asyncio.create_task(coro)
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.done():
                task.result()
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return result


class UnitRunner:
    def __init__(self, config, unit, channel, withdrawal, spool, clock):
        self.config, self.unit, self.channel = config, unit, channel
        self.withdrawal, self.spool, self.clock = withdrawal, spool, clock
        self.supervisor = Supervisor(
            unit,
            Path(config["state"]) / "runs" / sha256(unit.parking.encode()).hexdigest(),
        )
        self.enabled = True
        self.reset = asyncio.Event()
        self.shutdown = asyncio.Event()
        self.phase = "stopped"
        self.publication = None
        self.last_grant = None
        self.expected_generation = None
        self.start_deadline = None
        self.reader = None
        self.pending_capture = None
        self.capture_job = None
        self.started_at = None
        self.last_capture = None
        self.recovery_blocked = False

    def activation_guard(self):
        if not self.enabled or self.reset.is_set() or self.shutdown.is_set():
            raise SafetyError("requested_stop")
        if self.start_deadline is not None and time.monotonic() >= self.start_deadline:
            raise SafetyError("start_deadline_expired")

    def capture_once(self, publication):
        # The job remains owned by the runner across cancellation/reconnect.
        # No asyncio cancellation can discard a Reader result before its commit.
        capture = self.pending_capture
        if capture is None:
            capture = self.reader.poll(time.monotonic())
            self.pending_capture = capture
        if capture is None:
            return None
        self.activation_guard()
        publication.run_id = capture.document["run_id"]
        self.spool.authority(
            self.unit.parking, publication.grant.SerializeToString(), publication.run_id
        )

        def make_wire():
            self.activation_guard()
            return freeze(
                self.config, self.unit, publication.grant, capture, self.clock
            )

        self.spool.capture(
            self.unit.parking,
            publication.grant.agent_session_id,
            publication.run_id,
            int(capture.document["publication"]["event_index"]),
            sha256(
                sha256(capture.raw).digest() + sha256(capture.event_raw).digest()
            ).digest(),
            make_wire,
        )
        self.pending_capture = None
        return capture

    async def collect(self, publication):
        if self.reader is None:
            self.reader = Reader(
                self.supervisor.output, self.unit.spatial, policy=self.unit.policy
            )
            self.started_at = self.last_capture = time.monotonic()
        while True:
            self.activation_guard()
            if not self.supervisor.alive():
                raise SafetyError("engine_exited")
            if self.capture_job is None:
                self.capture_job = asyncio.create_task(
                    asyncio.to_thread(self.capture_once, publication)
                )
            job = self.capture_job
            try:
                capture = await asyncio.shield(job)
            except FileNotFoundError:
                self.capture_job = None
                if time.monotonic() - self.started_at > 120:
                    raise SafetyError("engine_startup_timeout")
                capture = None
            else:
                self.capture_job = None
            self.activation_guard()
            if capture:
                self.last_capture = time.monotonic()
                if capture.document["mode"] == "rtsp":
                    bound = await asyncio.to_thread(
                        self.clock.uncertainty, required=True
                    )
                    age = (
                        time.time() - utc(capture.document["published_at"]).timestamp()
                    )
                    self.last_capture -= max(0, age) + bound / 1000
                self.activation_guard()
                self.phase = "running"
                self.source_mode = capture.document["mode"]
            elif publication.run_id:
                await asyncio.to_thread(self.clock.uncertainty, required=False)
                if (
                    getattr(self, "source_mode", None) == "rtsp"
                    and time.monotonic() - self.last_capture >= 5
                ):
                    raise SafetyError("source_no_progress")

            def run_size():
                local = sum(
                    f.stat().st_size
                    for f in self.supervisor.root.rglob("*")
                    if f.is_file()
                )
                global_size = sum(
                    f.stat().st_size
                    for f in self.supervisor.root.parent.rglob("*")
                    if f.is_file()
                )
                return local if global_size <= 512 * 1024**2 else 129 * 1024**2

            if await asyncio.to_thread(run_size) > 128 * 1024**2:
                raise SafetyError("run_log_quota")
            await asyncio.sleep(0.05)

    async def cleanup(self, publication):
        self.enabled = False
        self.phase = "withdrawing"

        async def withdraw():
            reason = (
                p.AGENT_SHUTDOWN
                if self.shutdown.is_set()
                else (p.OPERATOR_STOP if self.reset.is_set() else p.SOURCE_FAILED)
            )
            await self.withdrawal.send(
                self.unit, publication.grant, publication.run_id, reason
            )
            await asyncio.to_thread(self.spool.clear_authority, self.unit.parking)

        try:
            if publication.grant is not None:
                try:
                    await asyncio.wait_for(withdraw(), 8)
                except (
                    SafetyError,
                    OSError,
                    sqlite3.Error,
                    grpc.aio.AioRpcError,
                    TimeoutError,
                ):
                    log("withdrawal_unconfirmed", self.unit.parking)
        finally:
            # Local ownership is released even if withdrawal fails or is cancelled.
            await finish_cleanup(self.supervisor.stop())
            if self.capture_job is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(self.capture_job), 5)
                except TimeoutError:
                    self.recovery_blocked = True
                    log("capture_io_unconfirmed", self.unit.parking)
                except Exception:
                    # Observe a failed capture that already stopped the unit.
                    pass
                if self.capture_job.done():
                    self.capture_job = None
            self.enabled = False
            self.phase = "stopped"
            self.publication = None

    async def session(self, publication):
        tasks = [
            asyncio.create_task(coro)
            for coro in [
                publication.receive(),
                publication.send_pending(),
                publication.heartbeat(),
                self.collect(publication),
            ]
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for task in done:
                task.result()
        finally:
            publication.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self):
        while not self.shutdown.is_set():
            if not self.enabled:
                await asyncio.sleep(0.05)
                continue
            self.reset.clear()
            publication = Publication(
                self.config,
                self.unit,
                self.channel,
                self.spool,
                clock=self.clock,
                activation_guard=self.activation_guard,
            )
            self.publication = publication
            retry = 0
            try:
                self.phase = "starting"
                if (
                    self.start_deadline is not None
                    and time.monotonic() >= self.start_deadline
                ):
                    raise SafetyError("start_deadline_expired")
                await publication.open()
                if (
                    self.start_deadline is not None
                    and time.monotonic() >= self.start_deadline
                ):
                    raise SafetyError("start_deadline_expired")
                g = publication.grant
                if (
                    self.expected_generation is not None
                    and g.fencing_generation != self.expected_generation
                ):
                    raise SafetyError("command_generation_not_granted")
                if self.last_grant is not None and (
                    g.fencing_generation <= self.last_grant.fencing_generation
                    or g.agent_session_id == self.last_grant.agent_session_id
                ):
                    raise SafetyError("fresh_authority_required")
                self.last_grant = g
                # Session ownership persisted before starting Engine. Restart
                # uses this target only to withdraw, never to resume authority.
                await asyncio.to_thread(
                    self.spool.authority,
                    self.unit.parking,
                    publication.grant.SerializeToString(),
                )
                await self.supervisor.start()
                self.reader = None
                self.pending_capture = None
                self.started_at = self.last_capture = time.monotonic()
                while True:
                    try:
                        await self.session(publication)
                    except (grpc.aio.AioRpcError, ConnectionError, TimeoutError):
                        if (
                            self.reset.is_set()
                            or self.shutdown.is_set()
                            or time.monotonic() >= publication.deadline
                        ):
                            raise SafetyError("transport_fenced")
                        delay = min(30, 0.5 * (2 ** min(retry, 6))) * random.uniform(
                            0.75, 1.25
                        )
                        retry += 1
                        # Wait interruptibly, bounded by the current lease.
                        end = min(time.monotonic() + delay, publication.deadline)
                        while time.monotonic() < end:
                            if (
                                self.reset.is_set()
                                or self.shutdown.is_set()
                                or not self.supervisor.alive()
                            ):
                                raise SafetyError("source_failed_during_backoff")
                            if getattr(self, "source_mode", None) == "rtsp":
                                # Conservative disconnection does not manufacture
                                # freshness; no progress within5s ends the run.
                                if delay >= 5:
                                    raise SafetyError("source_transport_timeout")
                            await asyncio.sleep(0.05)
                        await publication.open()
            except asyncio.CancelledError:
                raise
            except (
                SafetyError,
                OSError,
                sqlite3.Error,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
            ) as error:
                log(
                    (
                        str(error)
                        if isinstance(error, SafetyError)
                        else "unit_local_failure"
                    ),
                    self.unit.parking,
                )
                self.enabled = False
            except (grpc.aio.AioRpcError, ConnectionError, TimeoutError):
                log("handshake_unavailable", self.unit.parking)
                self.enabled = False
            finally:
                publication.cancel()
                await finish_cleanup(self.cleanup(publication))

    async def command(self, kind, generation):
        if kind in (p.STOP, p.RESTART):
            self.enabled = False
            self.reset.set()
            while self.phase != "stopped":
                await asyncio.sleep(0.02)
        if kind in (p.START, p.RESTART):
            self.expected_generation = (
                generation if kind == p.START and self.phase == "stopped" else None
            )
            self.reset.clear()
            self.enabled = True
            # Lifecycle acceptance; source qualification remains owned by Engine.
            while self.phase not in {"running"}:
                self.activation_guard()
                if not self.enabled:
                    raise SafetyError("unit_start_failed")
                await asyncio.sleep(0.02)


class Agent:
    def __init__(self, config, units, *, spool=None):
        self.config, self.units = config, units
        self.profiles = {u.parking: u for u in units}
        self.spool = spool if spool is not None else Spool(config["state"])
        self.publication_channel, self.control_channel = channels(config)
        self.clock = Clock(config["clock_proof"])
        self.withdrawal = Withdrawal(config, self.control_channel, self.spool)
        self.runners = {
            u.parking: UnitRunner(
                config,
                u,
                self.publication_channel,
                self.withdrawal,
                self.spool,
                self.clock,
            )
            for u in units
        }
        self.stop = asyncio.Event()
        self.control_call = None
        self.command_locks = {u.parking: asyncio.Lock() for u in units}
        for runner in self.runners.values():
            runner.recovery_blocked = True

    @classmethod
    async def create(cls, config, units):
        spool = await asyncio.to_thread(Spool, config["state"])
        return cls(config, units, spool=spool)

    async def recover(self):
        from types import SimpleNamespace

        old = {
            parking: (wire, run)
            for parking, wire, run in await asyncio.to_thread(self.spool.authorities)
        }
        semaphore = asyncio.Semaphore(4)

        async def recover_one(parking):
            runner = self.runners.get(parking)
            unit = runner.unit if runner else SimpleNamespace(parking=parking)
            async with semaphore:
                try:
                    if parking in old:
                        wire, run = old[parking]
                        grant = p.SessionGrant.FromString(wire)
                        await self.withdrawal.send(unit, grant, run, p.AGENT_SHUTDOWN)
                        await asyncio.to_thread(self.spool.clear_authority, parking)
                    row = await asyncio.to_thread(self.spool.withdrawal, parking)
                    if row and not row[2]:
                        await self.withdrawal.retry(parking, row[0])
                    if runner:
                        runner.recovery_blocked = False
                except (SafetyError, OSError, sqlite3.Error, grpc.aio.AioRpcError):
                    if runner:
                        runner.enabled = False
                    log("parking_recovery_unconfirmed", parking)

        await asyncio.gather(
            *(recover_one(parking) for parking in set(old) | set(self.runners))
        )

    async def handle(self, command):
        if command.kind == p.ROUTE:
            from .routing import handle
            return await handle(self, command)
        result = p.CommandResult(
            command_id=command.command_id,
            parking_id=command.parking_id,
            fencing_generation=command.fencing_generation,
            status="REJECTED",
        )
        fresh = False
        try:
            if (
                not command.command_id
                or len(command.command_id) > 160
                or command.request
                or command.HasField("routing")
                or command.kind not in (p.START, p.STOP, p.RESTART, p.APPLY_CONFIGURATION)
            ):
                raise SafetyError("unsupported_command")
            runner = self.runners.get(command.parking_id)
            managed_stop = (command.kind == p.STOP and command.HasField("configuration")
                and command.configuration.configuration_revision > 0
                and len(command.configuration.package_sha256) == 32
                and command.desired_revision == command.configuration.package_sha256.hex())
            if (
                command.installation_epoch != self.config["installation_epoch"]
                or runner is None
                or runner.recovery_blocked
                or (command.kind != p.APPLY_CONFIGURATION and not managed_stop and command.desired_revision != runner.unit.manifest_hash
                    and not (command.kind == p.STOP and command.desired_revision == runner.unit.package_sha256.hex()))
            ):
                raise SafetyError("command_scope_pin")
            fresh, stored = await asyncio.to_thread(
                self.spool.begin_command,
                command.command_id,
                command.SerializeToString(),
            )
            if not fresh:
                return (
                    self.spool.command_result(command, stored)
                    if stored
                    else p.CommandResult(
                        command_id=command.command_id,
                        parking_id=command.parking_id,
                        fencing_generation=command.fencing_generation,
                        status="INDETERMINATE",
                    )
                )
            uncertainty = await asyncio.to_thread(self.clock.uncertainty, required=True)
            remaining = (
                utc(command.deadline_utc).timestamp() - time.time() - uncertainty / 1000
            )
            if not 0 < remaining <= (180 if command.kind == p.APPLY_CONFIGURATION else 60):
                raise SafetyError("command_deadline")
            if command.kind == p.START and runner.phase == "withdrawing":
                raise SafetyError("unit_withdrawing")
            grant = runner.publication.grant if runner.publication else None
            if grant is None:
                if command.kind != p.APPLY_CONFIGURATION and not (managed_stop and runner.phase == "stopped") and (command.kind != p.START or runner.phase != "stopped"):
                    raise SafetyError("command_requires_authority")
            elif command.kind != p.APPLY_CONFIGURATION and (command.fencing_generation < grant.fencing_generation if managed_stop else command.fencing_generation != grant.fencing_generation):
                raise SafetyError("command_fence")
            try:
                if command.kind in (p.START, p.RESTART, p.APPLY_CONFIGURATION):
                    runner.start_deadline = time.monotonic() + remaining
                if command.kind == p.APPLY_CONFIGURATION:
                    from .configuration_reconcile import apply
                    observed = await asyncio.wait_for(apply(self, runner, command), remaining)
                    result.observed.CopyFrom(observed)
                else:
                    await asyncio.wait_for(runner.command(command.kind, command.fencing_generation), remaining)
                runner.start_deadline = None
                result.status = "APPLIED"
            except (SafetyError, TimeoutError, OSError, grpc.aio.AioRpcError):
                runner.enabled = False
                runner.reset.set()
                result.status = "FAILED"
        except asyncio.CancelledError:
            if fresh:
                runner.enabled = False
                runner.reset.set()
                result.status = "FAILED"
                await finish_cleanup(
                    asyncio.to_thread(
                        self.spool.finish_command,
                        command.command_id,
                        result.SerializeToString(),
                    )
                )
            raise
        except (SafetyError, ValueError, OSError, sqlite3.Error):
            pass
        if fresh:
            await asyncio.to_thread(
                self.spool.finish_command,
                command.command_id,
                result.SerializeToString(),
            )
        return result

    async def control(self):
        backoff = 0.5
        while not self.stop.is_set():
            call = self.control_channel.stream_stream(
                "/parkvision.integration.v1.AgentControl/Connect",
                request_serializer=p.ControlAgentFrame.SerializeToString,
                response_deserializer=lambda raw: parse(p.Command, raw, limit=256 * 1024),
            )(timeout=1800)
            self.control_call = call
            workers = set()
            busy_parkings = set()
            results = asyncio.Queue(maxsize=8)

            async def handle_one(command):
                lock = self.command_locks.get(command.parking_id)
                if lock is None:
                    result = p.CommandResult(
                        command_id=command.command_id, status="REJECTED"
                    )
                else:
                    async with lock:
                        result = await self.handle(command)
                await results.put(result)

            async def write_results():
                while True:
                    result = await results.get()
                    await asyncio.wait_for(
                        call.write(p.ControlAgentFrame(result=result)), 5
                    )

            writer = None
            try:
                await asyncio.wait_for(
                    call.write(
                        p.ControlAgentFrame(
                            hello=p.ControlHello(
                                agent_id=self.config["agent_id"],
                                installation_epoch=self.config["installation_epoch"],
                            )
                        )
                    ),
                    5,
                )
                writer = asyncio.create_task(write_results())
                while True:
                    reading = asyncio.create_task(call.read())
                    done, _ = await asyncio.wait(
                        [reading, writer], return_when=asyncio.FIRST_COMPLETED
                    )
                    if writer in done:
                        reading.cancel()
                        await asyncio.gather(reading, return_exceptions=True)
                        writer.result()
                    command = reading.result()
                    if command is grpc.aio.EOF:
                        raise ConnectionError()
                    if not isinstance(command, p.Command):
                        raise SafetyError("invalid_control_wire")
                    if len(workers) >= 4 or command.parking_id in busy_parkings:
                        await results.put(
                            p.CommandResult(
                                command_id=command.command_id,
                                parking_id=command.parking_id,
                                fencing_generation=command.fencing_generation,
                                status="BUSY",
                            )
                        )
                    else:
                        worker = asyncio.create_task(handle_one(command))
                        workers.add(worker)
                        busy_parkings.add(command.parking_id)

                        def finished(done, parking=command.parking_id):
                            workers.discard(done)
                            busy_parkings.discard(parking)
                            if not done.cancelled() and done.exception() is not None:
                                log("control_handler_failed", parking)

                        worker.add_done_callback(finished)
                    backoff = 0.5
            except (grpc.aio.AioRpcError, TimeoutError, ConnectionError, SafetyError):
                try:
                    await asyncio.wait_for(
                        self.stop.wait(), backoff * random.uniform(0.75, 1.25)
                    )
                except TimeoutError:
                    pass
                backoff = min(30, backoff * 2)
            finally:
                call.cancel()
                if writer:
                    writer.cancel()
                for worker in workers:
                    worker.cancel()
                await asyncio.gather(
                    *workers, *([writer] if writer else []), return_exceptions=True
                )

    async def run(self):
        tasks = []
        from .operations import monitor
        monitoring = asyncio.create_task(monitor(self))
        try:
            control = asyncio.create_task(self.control())
            tasks = [control]
            recovery = asyncio.create_task(self.recover())
            stopping = asyncio.create_task(self.stop.wait())
            try:
                done, _ = await asyncio.wait(
                    [recovery, stopping], return_when=asyncio.FIRST_COMPLETED
                )
                if stopping in done:
                    return
                recovery.result()
            finally:
                recovery.cancel()
                stopping.cancel()
                await asyncio.gather(recovery, stopping, return_exceptions=True)
            tasks = [asyncio.create_task(r.run()) for r in self.runners.values()] + [
                control
            ]
            await self.stop.wait()
        finally:
            for runner in self.runners.values():
                runner.shutdown.set()
                runner.reset.set()
            if self.control_call:
                self.control_call.cancel()
            # Unit loops are allowed to perform withdrawal before SIGTERM wait.
            for task in tasks[:-1]:
                try:
                    await asyncio.wait_for(asyncio.shield(task), 25)
                except (TimeoutError, asyncio.CancelledError):
                    task.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.publication_channel.close()
            await self.control_channel.close()
            monitoring.cancel()
            await asyncio.gather(monitoring, return_exceptions=True)
            await asyncio.to_thread(self.spool.close)
