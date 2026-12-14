"""Only the pinned existing Engine CLI; bounded process groups and log sinks."""

import asyncio
import os
import signal
import uuid
from pathlib import Path
from collections import deque
from time import monotonic
from .files import SafetyError, directory


class Supervisor:
    stop_grace_seconds = 15
    kill_wait_seconds = 3
    drain_wait_seconds = 1

    def __init__(self, unit, root):
        self.unit = unit
        self.root = directory(root)
        self.process = None
        self.output = None
        self.starts = deque(maxlen=4)
        self.drains = []
        self.last_exit = None

    async def start(self):
        if self.process is not None and self.process.returncode is None:
            return
        now = monotonic()
        if len(self.starts) >= 3 and now - self.starts[-3] < 300:
            raise SafetyError("restart_budget")
        await asyncio.to_thread(self.unit.verify)
        self.starts.append(now)
        self.output = self.root / uuid.uuid4().hex
        # No shell. Inherited environment is deliberately bounded; RTSP URLs
        # are owned by the immutable Engine manifest, never command payloads.
        env = {
            k: v
            for k, v in os.environ.items()
            if k in {"PATH", "HOME", "LANG", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES"}
        }
        if os.getenv("PARKVISION_PREVIEW") == "1":
            env["PARKVISION_PREVIEW_MAP"] = self.unit.map_hash.hex()
        env.update(
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="2",
            MKL_NUM_THREADS="2",
            PYTHONDONTWRITEBYTECODE="1",
        )
        self.process = await asyncio.create_subprocess_exec(
            self.unit.engine_python,
            str(Path(__file__).with_name("engine_entry.py")),
            str(os.getpid()),
            "--manifest",
            str(self.unit.manifest),
            "--output-dir",
            str(self.output),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            env=env,
        )

        # Read and discard bounded chunks; diagnostics contain exit code and
        # agent reason codes. Never persist raw Engine stderr/RTSP credentials.
        async def drain(stream):
            while await stream.read(4096):
                pass

        self.drains = [
            asyncio.create_task(drain(s))
            for s in [self.process.stdout, self.process.stderr]
        ]

    def alive(self):
        return self.process is not None and self.process.returncode is None

    async def stop(self):
        if self.process is None:
            return
        process = self.process
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), self.stop_grace_seconds)
            except TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(process.wait(), self.kill_wait_seconds)
                except TimeoutError as error:
                    raise SafetyError("engine_not_reaped") from error
        self.last_exit = process.returncode
        try:
            await asyncio.wait_for(
                asyncio.gather(*self.drains, return_exceptions=True),
                self.drain_wait_seconds,
            )
        except TimeoutError:
            # Descendants may still own pipes after the group leader exited.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            for task in self.drains:
                task.cancel()
            await asyncio.gather(*self.drains, return_exceptions=True)
        self.process = None
