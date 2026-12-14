"""Private clock proof from the host's existing chronyd, not a synthetic assertion."""
import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

def bound(row, now, query_seconds):
    fields=row.strip().split(',')
    if len(fields)!=14 or fields[13]!='Normal' or not 1<=int(fields[2])<=15:
        raise ValueError('chrony_not_synchronized')
    reference=float(fields[3]);offset=abs(float(fields[4]));delay=float(fields[10]);dispersion=float(fields[11])
    if not all(math.isfinite(n) for n in [reference,offset,delay,dispersion,query_seconds]) or delay<0 or dispersion<0 or not 0<=now-reference<600:
        raise ValueError('chrony_stale_or_invalid')
    # Root distance + local correction + full command RTT + 10ms margin.
    # Each endpoint stays below 125ms, preserving the combined 250ms ceiling.
    uncertainty=math.ceil(1000*(offset+delay/2+dispersion+query_seconds+.010))
    if not 0<uncertainty<=125:raise ValueError('chrony_uncertainty_exceeded')
    return uncertainty

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--directory',type=Path,required=True);a=p.parse_args()
    os.umask(0o077);done=threading.Event()
    for sig in [signal.SIGTERM,signal.SIGINT]:signal.signal(sig,lambda *_:done.set())
    try:
        while not done.is_set():
            try:
                started=time.monotonic();row=subprocess.check_output(['chronyc','-c','tracking'],text=True,timeout=2,stderr=subprocess.DEVNULL)
                uncertainty=bound(row,time.time(),time.monotonic()-started)
                temporary=a.directory/'proof.next'
                temporary.write_text(json.dumps(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(timespec='microseconds'),uncertainty_ms=uncertainty)))
                temporary.replace(a.directory/'proof.json')
            except (OSError,ValueError,subprocess.SubprocessError):
                (a.directory/'proof.json').unlink(missing_ok=True)
            done.wait(2)
    finally:
        (a.directory/'proof.json').unlink(missing_ok=True)

if __name__=='__main__':main()
