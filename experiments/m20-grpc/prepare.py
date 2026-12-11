"""Create disposable test PKI and copy an original Engine snapshot plus matching journal record."""

import argparse, hashlib, json, pathlib, subprocess

ap = argparse.ArgumentParser()
ap.add_argument("--certs", required=True)
ap.add_argument("--evidence", required=True)
ap.add_argument("--engine-output", required=True)
ap.add_argument("--map", required=True)
a = ap.parse_args()
C = pathlib.Path(a.certs)
E = pathlib.Path(a.evidence)
S = pathlib.Path(a.engine_output)
C.mkdir(mode=0o700, parents=True, exist_ok=True)
E.mkdir(parents=True, exist_ok=True)
if any(C.iterdir()):
    raise SystemExit(
        "Certificate directory must be empty; never overwrite existing keys."
    )


def run(*args):
    subprocess.run(
        args, cwd=C, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )


run(
    "openssl",
    "req",
    "-x509",
    "-newkey",
    "rsa:2048",
    "-nodes",
    "-keyout",
    "ca.key",
    "-out",
    "ca.crt",
    "-days",
    "2",
    "-subj",
    "/CN=M20 Disposable CA",
)
for name, san, eku in [
    ("server", "DNS:localhost", "serverAuth"),
    ("agent", "URI:urn:parkvision:agent:m20-agent", "clientAuth"),
    ("unenrolled", "URI:urn:parkvision:agent:other", "clientAuth"),
]:
    run(
        "openssl",
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        name + ".key",
        "-out",
        name + ".csr",
        "-subj",
        "/CN=" + name,
    )
    (C / (name + ".ext")).write_text(
        "basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage="
        + eku
        + "\nsubjectAltName="
        + san
        + "\n"
    )
    run(
        "openssl",
        "x509",
        "-req",
        "-in",
        name + ".csr",
        "-CA",
        "ca.crt",
        "-CAkey",
        "ca.key",
        "-CAcreateserial",
        "-out",
        name + ".crt",
        "-days",
        "2",
        "-extfile",
        name + ".ext",
    )
run(
    "openssl",
    "req",
    "-x509",
    "-newkey",
    "rsa:2048",
    "-nodes",
    "-keyout",
    "rogue.key",
    "-out",
    "rogue.crt",
    "-days",
    "2",
    "-subj",
    "/CN=rogue",
)
for key in C.glob("*.key"):
    key.chmod(0o600)
b = (S / "snapshot.json").read_bytes()
s = json.loads(b)
event = next(
    line
    for line in (S / "events.jsonl").read_bytes().splitlines()
    if json.loads(line).get("snapshot", {}).get("publication") == s["publication"]
)
if json.loads(event)["snapshot"] != s:
    raise SystemExit("Journal mismatch")
(E / "engine.map.json").write_bytes(pathlib.Path(a.map).read_bytes())
(E / "engine.snapshot.json").write_bytes(b)
(E / "engine.event.json").write_bytes(event)
(E / "engine-provenance.json").write_text(
    json.dumps(
        {
            "snapshot_source": str(S / "snapshot.json"),
            "snapshot_sha256": hashlib.sha256(b).hexdigest(),
            "event_source": str(S / "events.jsonl"),
            "journal_source_sha256": hashlib.sha256(
                (S / "events.jsonl").read_bytes()
            ).hexdigest(),
            "selected_event_sha256": hashlib.sha256(event).hexdigest(),
            "identity": s["publication"],
            "bytes": len(b),
            "classification": "Original Engine bytes; transport-only test, not live qualification.",
        },
        indent=2,
    )
)
