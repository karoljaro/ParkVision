"""Linux child bootstrap: an Agent crash must not leave an orphan Engine.

Only fixed stdlib setup and the accepted CLI. No manifest/payload supplies code.
Service/container cgroups remain the outer resource and descendant boundary.
"""

import ctypes
import os
import runpy
import signal
import sys


def main():
    parent = int(sys.argv[1])
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
        raise SystemExit("Engine parent-death guard could not be established")
    sys.argv = ["parkvision-multi-camera", *sys.argv[2:]]
    runpy.run_module("parkvision.occupancy.runtime_cli", run_name="__main__")


if __name__ == "__main__":
    main()
