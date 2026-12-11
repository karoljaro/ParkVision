"""Bounded fixture pipeline timing: real accepted writer replace -> original read/spool -> real TLS RPC/DB COMMIT. No live inference."""

import argparse, asyncio, copy, hashlib, json, os, pathlib, statistics, tempfile, time, uuid
from unittest.mock import patch
import grpc
from parkvision.capture.occupancy_output import LiveOutput
from client import envelope
import probe_pb2 as q
import probe_pb2_grpc as rpc


async def main(a):
    E = pathlib.Path(a.evidence)
    C = pathlib.Path(a.certs)
    base = json.loads((E / "engine.snapshot.json").read_bytes())
    map_bytes = (E / "engine.map.json").read_bytes()
    run = uuid.uuid4().hex
    work = pathlib.Path(tempfile.mkdtemp(prefix="pv-m20-pipeline-"))
    credentials = grpc.ssl_channel_credentials(
        (C / "ca.crt").read_bytes(),
        (C / "agent.key").read_bytes(),
        (C / "agent.crt").read_bytes(),
    )
    durations = []
    replace_at = 0
    real_replace = os.replace

    def timed_replace(src, dst):
        nonlocal replace_at
        real_replace(src, dst)
        if pathlib.Path(dst).name == "snapshot.json":
            replace_at = time.perf_counter_ns()

    async with grpc.aio.secure_channel(a.target, credentials) as channel:
        stub = rpc.CompatibilityProbeStub(channel)
        with LiveOutput(work / "engine") as writer:
            for i in range(100):
                s = copy.deepcopy(base)
                s["run_id"] = run
                s["publication"] = {"run_id": run, "event_index": str(i)}
                event = {
                    "schema_version": 2,
                    "event": "stopped",
                    "event_index": str(i),
                    "snapshot": s,
                }
                with patch(
                    "parkvision.capture.occupancy_output.os.replace",
                    side_effect=timed_replace,
                ):
                    writer.publish(event, s)
                snapshot = (work / "engine/snapshot.json").read_bytes()
                journal = (work / "engine/events.jsonl").read_bytes().splitlines()[-1]
                frozen = envelope(snapshot, journal, map_bytes)
                spool = work / "frozen.pb"
                with spool.open("wb") as stream:
                    stream.write(frozen.envelope_wire)
                    stream.flush()
                    os.fsync(stream.fileno())
                fd = os.open(work, os.O_DIRECTORY)
                os.fsync(fd)
                os.close(fd)
                r = await stub.CommitProbe(
                    q.ProbeRequest(
                        publication=frozen,
                        text="pipeline-" + run + "-" + str(i),
                        journal_record_utf8=journal,
                    ),
                    timeout=10,
                )
                assert (
                    r.disposition == "accepted"
                    and r.envelope_sha256 == hashlib.sha256(spool.read_bytes()).digest()
                )
                durations.append((time.perf_counter_ns() - replace_at) / 1e6)
    durations.sort()
    result = {
        "status": "PASS",
        "n": len(durations),
        "p50_ms": statistics.median(durations),
        "p95_ms": durations[94],
        "p99_ms": durations[98],
        "samples_ms": durations,
        "scope": "New synthetic identity on full actual terminal payload; unmodified Engine LiveOutput performs real replace/fsync. Includes file read, envelope, spool fsync, mTLS and test ledger COMMIT/reply. Excludes inference, production Agent/lease/projection/history/SSE. ACK RTT is conservative upper bound for observed commit completion.",
    }
    (E / "pipeline.json").write_text(json.dumps(result, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k != "samples_ms"}, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="localhost:58447")
    ap.add_argument("--certs", required=True)
    ap.add_argument("--evidence", required=True)
    asyncio.run(main(ap.parse_args()))
