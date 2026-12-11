"""M2.0 transport probe. Echo responses never claim database commit or live validity."""

import argparse, asyncio, hashlib, json, os, pathlib, resource, statistics, time, zlib
import grpc
import integration_pb2 as p
import probe_pb2 as q
import probe_pb2_grpc as rpc


def digest(b):
    return hashlib.sha256(b).digest()


def envelope(snapshot, event, map_bytes):
    s = json.loads(snapshot)
    m = json.loads(map_bytes)
    configs = {(c["parking_id"], c["camera_id"]): c for c in m["cameras"]}
    e = p.PublicationEnvelope(
        envelope_version=1,
        installation_epoch="00000000-0000-4000-8000-000000000001",
        agent_id="m20-agent",
        parking_id="clearpix-school-pilot",
        fencing_generation=1,
        lease_id="probe-not-a-lease",
        agent_session_id="probe-session",
        run_id=s["run_id"],
        event_index=int(s["publication"]["event_index"]),
        map=p.Pin(id=s["map_id"], revision=s["map_revision"], sha256=digest(map_bytes)),
        snapshot_utf8=snapshot,
        snapshot_sha256=digest(snapshot),
        source_event=p.SourceEvent(
            event_type=json.loads(event)["event"], journal_record_sha256=digest(event)
        ),
        forwarded_at_utc="2026-12-10T22:00:00Z",
        clock_uncertainty_ms=0,
        source_class=p.DEMONSTRATION,
        source_kind=s["kind"],
    )
    for c in s["cameras"]:
        config = configs[c["parking_id"], c["camera_id"]]
        e.cameras.add(
            camera=p.CameraKey(parking_id=c["parking_id"], camera_id=c["camera_id"]),
            session_id=c["session_id"],
            configuration=p.Pin(
                id=c["camera_id"],
                revision=config["configuration_revision"],
                sha256=bytes.fromhex(config["configuration_sha256"]),
            ),
        )
    wire = e.SerializeToString()
    return p.FrozenPublication(envelope_wire=wire, envelope_sha256=digest(wire))


async def main(a):
    cert = pathlib.Path(a.certs)
    evidence = pathlib.Path(a.evidence)
    snapshot = (evidence / "engine.snapshot.json").read_bytes()
    event = (evidence / "engine.event.json").read_bytes()
    frozen = envelope(snapshot, event, (evidence / "engine.map.json").read_bytes())
    request = q.ProbeRequest(
        publication=frozen,
        journal_record_utf8=event,
        number=2**64 - 1,
        text="Łódź/駐車場 🚗 e\u0301 ≠ é",
        camera=p.CameraKey(parking_id="P/Łódź ?%\\", camera_id="kamera/一 + e\u0301"),
    )
    results = []
    metrics = {}
    start_cpu = time.process_time()

    def record(name, **extra):
        results.append(dict(name=name, status="PASS", **extra))
        print(json.dumps(results[-1], ensure_ascii=False), flush=True)

    def channel(identity="agent", missing=False):
        credentials = grpc.ssl_channel_credentials(
            (cert / "ca.crt").read_bytes(),
            None if missing else (cert / (identity + ".key")).read_bytes(),
            None if missing else (cert / (identity + ".crt")).read_bytes(),
        )
        return grpc.aio.secure_channel(
            a.target,
            credentials,
            options=[
                ("grpc.max_receive_message_length", 6 * 1024 * 1024),
                ("grpc.max_send_message_length", 7 * 1024 * 1024),
                ("grpc.http2.bdp_probe", 0),
            ],
        )

    def check(r):
        assert (
            r.snapshot == snapshot
            and r.number == 2**64 - 1
            and r.text == request.text
            and r.camera == request.camera
            and r.agent_id == "m20-agent"
            and r.fingerprint == frozen.envelope_sha256
        )

    async def expect(name, call, code):
        try:
            await call
        except grpc.aio.AioRpcError as ex:
            assert ex.code() == code, (ex.code(), code)
            record(name, code=ex.code().name)
            return
        raise AssertionError(name + " unexpectedly succeeded")

    try:
        async with channel() as ch:
            await asyncio.wait_for(ch.channel_ready(), 10)
            stub = rpc.CompatibilityProbeStub(ch)
            check(await stub.Unary(request, timeout=10))
            record("unary_mtls_exact_bytes_uint64_unicode_scope_identity")

            async def upload():
                for _ in range(7):
                    yield request

            reply = await stub.Upload(upload(), timeout=10)
            check(reply)
            assert reply.count == 7
            record("client_streaming", count=reply.count)
            stream_request = q.ProbeRequest()
            stream_request.CopyFrom(request)
            stream_request.repeat = 7
            replies = [r async for r in stub.Download(stream_request, timeout=10)]
            assert len(replies) == 7
            for r in replies:
                check(r)
            record("server_streaming", count=len(replies))
            replies = [r async for r in stub.Exchange(upload(), timeout=10)]
            assert len(replies) == 7
            for r in replies:
                check(r)
            record("bidirectional_streaming", count=len(replies))
            slow = q.ProbeRequest()
            slow.CopyFrom(request)
            slow.delay_ms = 1000
            await expect(
                "deadline",
                stub.Unary(slow, timeout=0.05),
                grpc.StatusCode.DEADLINE_EXCEEDED,
            )
            call = stub.Exchange()
            await call.write(slow)
            call.cancel()
            try:
                await call.read()
            except asyncio.CancelledError:
                pass
            assert await call.code() == grpc.StatusCode.CANCELLED
            record("stream_cancellation")
            bad = q.ProbeRequest()
            bad.CopyFrom(request)
            bad.disconnect = True

            async def failed():
                yield bad

            try:
                async for _ in stub.Exchange(failed(), timeout=5):
                    pass
            except grpc.aio.AioRpcError as ex:
                assert ex.code() == grpc.StatusCode.UNAVAILABLE
            else:
                raise AssertionError("no disconnect")
            check(await stub.Unary(request, timeout=5))
            record("stream_disconnect_and_new_stream", same_channel=True)
            invalid = q.ProbeRequest()
            invalid.CopyFrom(request)
            invalid.publication.envelope_sha256 = b"0" * 32
            await expect(
                "bad_envelope_hash",
                stub.Unary(invalid, timeout=5),
                grpc.StatusCode.INVALID_ARGUMENT,
            )
            for name, mutate in [
                ("spoofed_agent", lambda e: setattr(e, "agent_id", "other")),
                ("foreign_parking", lambda e: setattr(e, "parking_id", "other")),
                ("missing_map", lambda e: e.ClearField("map")),
                ("missing_camera_key", lambda e: e.cameras[0].ClearField("camera")),
                (
                    "missing_camera_configuration",
                    lambda e: e.cameras[0].ClearField("configuration"),
                ),
                ("missing_source_event", lambda e: e.ClearField("source_event")),
                ("wrong_identity", lambda e: setattr(e, "event_index", 0)),
                ("unknown_source_enum", lambda e: setattr(e, "source_class", 999)),
                ("wrong_map_hash", lambda e: setattr(e.map, "sha256", b"0" * 32)),
                (
                    "wrong_camera_pin",
                    lambda e: setattr(e.cameras[0].configuration, "revision", 999),
                ),
                ("missing_presence", lambda e: e.ClearField("event_index")),
                (
                    "wrong_source_hash",
                    lambda e: setattr(e, "snapshot_sha256", b"0" * 32),
                ),
            ]:
                e = p.PublicationEnvelope.FromString(frozen.envelope_wire)
                mutate(e)
                wire = e.SerializeToString()
                invalid.CopyFrom(request)
                invalid.publication.CopyFrom(
                    p.FrozenPublication(
                        envelope_wire=wire, envelope_sha256=digest(wire)
                    )
                )
                await expect(
                    name,
                    stub.Unary(invalid, timeout=5),
                    grpc.StatusCode.INVALID_ARGUMENT,
                )
                if name in {
                    "missing_map",
                    "missing_camera_key",
                    "missing_camera_configuration",
                    "missing_source_event",
                }:
                    check(await stub.Unary(request, timeout=5))
                    record(name + "_valid_followup")
            # Forward-compatible unknown fields survive as original wire bytes; no reserialization hashing.
            wire = frozen.envelope_wire + b"\xa0\x06\x07"  # field 100, varint 7
            unknown = q.ProbeRequest()
            unknown.CopyFrom(request)
            unknown.publication.CopyFrom(
                p.FrozenPublication(envelope_wire=wire, envelope_sha256=digest(wire))
            )
            r = await stub.Unary(unknown, timeout=5)
            assert r.fingerprint == digest(wire) and r.snapshot == snapshot
            record("unknown_field_original_wire_hash")
            for n in [0, 2**53 - 1, 2**53, 2**63, 2**64 - 1]:
                req = q.ProbeRequest()
                req.CopyFrom(request)
                req.number = n
                assert (await stub.Unary(req, timeout=5)).number == n
            record("uint64_boundary_matrix")
            huge = q.ProbeRequest()
            huge.CopyFrom(request)
            huge.padding = b"x" * (6 * 1024 * 1024)
            await expect(
                "receiver_message_limit",
                stub.Unary(huge, timeout=5),
                grpc.StatusCode.RESOURCE_EXHAUSTED,
            )
            # Actual HTTP/2 backpressure: slow receiver, large messages, sequential awaited writes.
            pressure = q.ProbeRequest()
            pressure.CopyFrom(request)
            pressure.delay_ms = 100
            pressure.padding = b"x" * (256 * 1024)
            call = stub.Exchange(timeout=15)
            written = 0
            stall = None
            try:
                for _ in range(200):
                    tick = time.perf_counter()
                    await asyncio.wait_for(call.write(pressure), 0.35)
                    written += 1
            except asyncio.TimeoutError:
                stall = time.perf_counter() - tick
            finally:
                call.cancel()
            assert stall is not None, "HTTP/2 write never blocked within 50 MiB"
            record(
                "http2_flow_control_slow_receiver",
                completed_writes=written,
                blocked_seconds=stall,
                message_bytes=pressure.ByteSize(),
            )
            # Application queue and blocked producer, in addition to C-core HTTP/2 buffering.
            queue = asyncio.Queue(maxsize=2)
            peak = 0

            async def producer():
                nonlocal peak
                for _ in range(20):
                    await queue.put(request)
                    peak = max(peak, queue.qsize())
                await queue.put(None)

            async def bounded_upload():
                while (r := await queue.get()) is not None:
                    await asyncio.sleep(0.005)
                    yield r

            producer_task = asyncio.create_task(producer())
            response = await stub.Upload(bounded_upload(), timeout=5)
            await producer_task
            assert peak == 2 and response.count == 20
            record("bounded_application_queue", peak=peak, capacity=2)
            # Sequential and parallel actual end-to-end TLS RPC incl existing source validation; no DB.
            for concurrency in [1, 8]:
                durations = []
                sem = asyncio.Semaphore(concurrency)

                async def one():
                    async with sem:
                        tick = time.perf_counter()
                        check(await stub.Unary(request, timeout=10))
                        durations.append((time.perf_counter() - tick) * 1000)

                tick = time.perf_counter()
                await asyncio.gather(*(one() for _ in range(200)))
                elapsed = time.perf_counter() - tick
                durations.sort()
                metrics["unary_concurrency_" + str(concurrency)] = {
                    "n": 200,
                    "seconds": elapsed,
                    "rpc_per_second": 200 / elapsed,
                    "p50_ms": statistics.median(durations),
                    "p95_ms": durations[189],
                    "p99_ms": durations[197],
                }
            # Real gRPC compression, enabled server response provider separately in server config.
            tick = time.perf_counter()
            for _ in range(50):
                check(
                    await stub.Unary(
                        request, timeout=10, compression=grpc.Compression.Gzip
                    )
                )
            metrics["gzip_rpc_50_seconds"] = time.perf_counter() - tick
            record("gzip_request_roundtrip")
        for identity, name, code in [
            ("rogue", "untrusted_client", grpc.StatusCode.UNAVAILABLE),
            (
                "unenrolled",
                "trusted_but_unenrolled_client",
                grpc.StatusCode.PERMISSION_DENIED,
            ),
        ]:
            async with channel(identity) as ch:
                await expect(
                    name, rpc.CompatibilityProbeStub(ch).Unary(request, timeout=3), code
                )
        async with channel(missing=True) as ch:
            await expect(
                "missing_client_certificate",
                rpc.CompatibilityProbeStub(ch).Unary(request, timeout=3),
                grpc.StatusCode.UNAVAILABLE,
            )
        async with channel() as ch:
            check(await rpc.CompatibilityProbeStub(ch).Unary(request, timeout=5))
            record("reconnect_new_tls_channel")
        # Serialization/copy/strict JSON cost on actual original Engine document.
        for name, operation in [
            ("json_parse", lambda: json.loads(snapshot)),
            ("sha256", lambda: digest(snapshot)),
            ("protobuf_serialize", lambda: request.SerializeToString()),
            (
                "protobuf_parse",
                lambda: q.ProbeRequest.FromString(request.SerializeToString()),
            ),
            ("zlib_deflate", lambda: zlib.compress(snapshot)),
        ]:
            n = 3000
            tick = time.perf_counter()
            for _ in range(n):
                operation()
            metrics[name + "_microseconds"] = (time.perf_counter() - tick) * 1e6 / n
        metrics.update(
            snapshot_bytes=len(snapshot),
            envelope_bytes=len(frozen.envelope_wire),
            request_bytes=request.ByteSize(),
            zlib_deflate_bytes=len(zlib.compress(snapshot)),
            cpu_seconds=time.process_time() - start_cpu,
            maxrss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        )
    except BaseException as ex:
        results.append({"name": "unexpected", "status": "FAIL", "error": repr(ex)})
        raise
    finally:
        (evidence / (a.label + "-results.json")).write_text(
            json.dumps(
                {"target": a.target, "tests": results, "metrics": metrics},
                indent=2,
                ensure_ascii=False,
            )
        )
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="localhost:58443")
    ap.add_argument("--certs", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--label", default="local")
    asyncio.run(main(ap.parse_args()))
