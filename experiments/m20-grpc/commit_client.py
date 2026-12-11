"""Experimental PostgreSQL commit/reply boundary, not M2.2 ingest."""

import argparse, asyncio, hashlib, json, pathlib, statistics, time, uuid
import grpc
from client import envelope
import integration_pb2 as p
import probe_pb2 as q
import probe_pb2_grpc as rpc


async def main(a):
    E = pathlib.Path(a.evidence)
    C = pathlib.Path(a.certs)
    f = envelope(
        (E / "engine.snapshot.json").read_bytes(),
        (E / "engine.event.json").read_bytes(),
        (E / "engine.map.json").read_bytes(),
    )
    (E / "commit-envelope.bin").write_bytes(f.envelope_wire)
    credentials = grpc.ssl_channel_credentials(
        (C / "ca.crt").read_bytes(),
        (C / "agent.key").read_bytes(),
        (C / "agent.crt").read_bytes(),
    )
    tests = []
    metrics = {}
    prefix = a.label + "-" + str(uuid.uuid4())
    async with grpc.aio.secure_channel(a.target, credentials) as ch:
        stub = rpc.CompatibilityProbeStub(ch)

        def req(key, phase=0):
            return q.ProbeRequest(
                publication=f,
                text=key,
                fault_phase=phase,
                journal_record_utf8=(E / "engine.event.json").read_bytes(),
            )

        if a.retry_key:
            r = await stub.CommitProbe(req(a.retry_key), timeout=10)
            assert r.disposition == "duplicate"
            tests.append(
                {
                    "name": "duplicate_after_backend_and_db_restart",
                    "status": "PASS",
                    "receipt_sequence": r.receipt_sequence,
                }
            )
        else:
            for phase, name in [
                (1, "before_commit_rollback"),
                (2, "after_commit_lost_reply"),
            ]:
                key = prefix + "-" + str(phase)
                try:
                    await stub.CommitProbe(req(key, phase), timeout=10)
                except grpc.aio.AioRpcError as ex:
                    assert ex.code() == grpc.StatusCode.UNAVAILABLE
                else:
                    raise AssertionError("missing injected failure")
                r = await stub.CommitProbe(req(key), timeout=10)
                assert r.disposition == ("accepted" if phase == 1 else "duplicate")
                tests.append({"name": name, "status": "PASS", "retry": r.disposition})
            key = prefix + "-duplicate"
            first = await stub.CommitProbe(req(key), timeout=10)
            second = await stub.CommitProbe(req(key), timeout=10)
            assert (
                first.disposition == "accepted"
                and second.disposition == "duplicate"
                and first.receipt_sequence == second.receipt_sequence
            )
            tests.append({"name": "duplicate_no_extra_row", "status": "PASS"})
            # Same experimental key, changed frozen metadata is conflict, even with same snapshot bytes.
            changed = p.PublicationEnvelope.FromString(f.envelope_wire)
            changed.forwarded_at_utc = "2026-12-10T22:00:01Z"
            wire = changed.SerializeToString()
            r = req(key)
            r.publication.CopyFrom(
                p.FrozenPublication(
                    envelope_wire=wire, envelope_sha256=hashlib.sha256(wire).digest()
                )
            )
            try:
                await stub.CommitProbe(r, timeout=10)
            except grpc.aio.AioRpcError as ex:
                assert ex.code() == grpc.StatusCode.ALREADY_EXISTS
            else:
                raise AssertionError("conflict accepted")
            tests.append({"name": "whole_envelope_conflict", "status": "PASS"})
            for concurrent in [1, 8]:
                durations = []
                sem = asyncio.Semaphore(concurrent)

                async def one(i):
                    async with sem:
                        tick = time.perf_counter()
                        r = await stub.CommitProbe(
                            req(prefix + "-bench-" + str(concurrent) + "-" + str(i)),
                            timeout=10,
                        )
                        assert r.disposition == "accepted"
                        durations.append(1000 * (time.perf_counter() - tick))

                tick = time.perf_counter()
                await asyncio.gather(*(one(i) for i in range(200)))
                seconds = time.perf_counter() - tick
                durations.sort()
                metrics["commit_rpc_concurrency_" + str(concurrent)] = {
                    "n": 200,
                    "seconds": seconds,
                    "per_second": 200 / seconds,
                    "p50_ms": statistics.median(durations),
                    "p95_ms": durations[189],
                    "p99_ms": durations[197],
                }
            (E / (a.label + "-retry-key.txt")).write_text(key)
    result = {
        "tests": tests,
        "metrics": metrics,
        "scope": "Test ledger only; original source bytes. No production lease/fencing/projection, no power-loss claim.",
    }
    (E / (a.label + "-commit.json")).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="localhost:58445")
    ap.add_argument("--certs", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--label", default="local")
    ap.add_argument("--retry-key")
    asyncio.run(main(ap.parse_args()))
