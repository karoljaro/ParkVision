"""Run the outgoing Engine Agent from a locally provisioned immutable manifest."""

import argparse
import asyncio
import os
from pathlib import Path
import signal
import sqlite3
import json
from .config import load
from .runtime import Agent


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate deployment without starting processes or connecting",
    )
    parser.add_argument("--status", action="store_true", help="Read private diagnostics without taking the running spool lock")
    args = parser.parse_args()

    async def run():
        config, units = await asyncio.to_thread(load, args.config)
        if args.status:
            from .files import read
            import time
            status = json.loads(read(Path(config["state"]) / "diagnostics.json", 131072))
            age = time.time() - status["observed_at_unix"]
            if not 0 <= age < 10:
                raise ValueError("diagnostics_stale")
            print(json.dumps(status))
            return
        if args.check:
            print(
                json.dumps(
                    {
                        "status": "VALID",
                        "parking_units": len(units),
                        "live_clock_proof_configured": config["clock_proof"]
                        is not None,
                    }
                )
            )
            return
        agent = await Agent.create(config, units)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, agent.stop.set)
        await agent.run()

    try:
        asyncio.run(run())
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        parser.exit(
            1, "Agent failed closed; check private deployment and local state.\n"
        )


if __name__ == "__main__":
    main()
