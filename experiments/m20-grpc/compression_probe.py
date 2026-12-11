"""Measure actual gzip (not just raw/zlib deflate) on accepted Engine payloads."""

import argparse, gzip, json, pathlib, time

ap = argparse.ArgumentParser()
ap.add_argument("snapshots", nargs="+")
a = ap.parse_args()
rows = []
for file in a.snapshots:
    b = pathlib.Path(file).read_bytes()
    n = 3000
    tick = time.process_time()
    for _ in range(n):
        c = gzip.compress(b, mtime=0)
    assert gzip.decompress(c) == b
    rows.append(
        {
            "snapshot": file,
            "bytes": len(b),
            "gzip_bytes": len(c),
            "ratio": len(c) / len(b),
            "gzip_cpu_microseconds": (time.process_time() - tick) * 1e6 / n,
            "n": n,
            "status": "PASS",
        }
    )
print(json.dumps(rows, indent=2))
