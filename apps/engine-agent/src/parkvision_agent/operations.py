"""Private local diagnostics, independent of publication and qualification.

No network service, source bytes, credentials, command payloads or RTSP URLs.
The status file is a measurement, never a clock proof or availability evidence.
"""
import asyncio
import json
import os
import shutil
import time
from pathlib import Path


def write_status(agent):
    now = time.monotonic()
    root = Path(agent.config["state"])
    spool = agent.spool.diagnostics()
    units = []
    for runner in agent.runners.values():
        publication = runner.publication
        inflight=tuple(publication.inflight.values()) if publication else ()
        units.append({
            "parking_id": runner.unit.parking,
            "phase": runner.phase,
            "engine_alive": runner.supervisor.alive(),
            "last_exit": runner.supervisor.last_exit,
            "source_age_seconds": None if runner.last_capture is None else max(0, now - runner.last_capture),
            "recovery_blocked": runner.recovery_blocked,
            "inflight_publications": len(inflight),
            "inflight_bytes": sum(len(v[1]) for v in inflight),
            "oldest_unacknowledged_seconds": max([now - v[3] for v in inflight], default=0),
            "lease_remaining_seconds": max(0, getattr(publication, "deadline", 0) - now) if publication else 0,
            "cameras": [{"camera_id": c.camera_id, "trust_mode": c.trust_mode} for c in runner.unit.policy.cameras],
        })
    disk = shutil.disk_usage(root)
    doc = {"schema_version": 1, "observed_at_unix": time.time(), "pid": os.getpid(),
           "status": "degraded" if any(u["recovery_blocked"] for u in units) or disk.free < 64 * 1024**2 else "healthy",
           "disk_free_bytes": disk.free, "spool": spool, "units": units}
    target = root / "diagnostics.json"
    temporary = root / "diagnostics.tmp"
    # State directory is owned by this process; never follow a planted final path.
    fd = os.open(temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(doc, stream, separators=(",", ":"))
    os.replace(temporary, target)


async def monitor(agent):
    while not agent.stop.is_set():
        try:
            await asyncio.to_thread(write_status, agent)
        except (OSError, ValueError, RuntimeError, __import__("sqlite3").Error):
            from .runtime import log
            log("diagnostics_unavailable")
        try:
            await asyncio.wait_for(agent.stop.wait(), 2)
        except TimeoutError:
            pass
