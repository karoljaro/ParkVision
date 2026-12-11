"""Repeat local M2.0 compatibility experiment. Run in isolated pinned Python environment."""

import argparse, asyncio, json, os, pathlib, subprocess, sys
import grpc

P = pathlib.Path(__file__).resolve().parent
ROOT = P.parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--work", required=True)
ap.add_argument("--engine-output", required=True)
ap.add_argument("--map", required=True)
ap.add_argument("--port", type=int, default=58447)
a = ap.parse_args()
W = pathlib.Path(a.work).resolve()
W.mkdir(parents=True, exist_ok=True)
E = W / "evidence"
E.mkdir(exist_ok=True)


def run(args, name, env=None):
    with (E / (name + ".log")).open("w") as log:
        subprocess.run(
            args, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=True
        )


run(
    [
        sys.executable,
        str(P / "prepare.py"),
        "--certs",
        str(W / "certs"),
        "--evidence",
        str(E),
        "--engine-output",
        a.engine_output,
        "--map",
        a.map,
    ],
    "prepare",
)
env = os.environ.copy()
env.update(M20_PYTHON=sys.executable, M20_GENERATED=str(W / "generated"))
run(["sh", str(P / "generate.sh")], "generate", env)
run(
    [
        sys.executable,
        str(P / "check_contract.py"),
        "--descriptor",
        str(W / "generated/contracts.pb"),
        "--baseline",
        str(ROOT / "contracts/engine-grpc/v1/descriptor-baseline.json"),
        "--self-test",
    ],
    "contract-gate",
)
run(["dotnet", "restore", str(P / "server/Probe.csproj"), "--locked-mode"], "restore")
run(
    [
        "dotnet",
        "publish",
        str(P / "server/Probe.csproj"),
        "--no-restore",
        "-c",
        "Release",
        "-o",
        str(W / "server"),
    ],
    "publish",
)
env.update(
    M20_CERTS=str(W / "certs"),
    M20_MAP=str(E / "engine.map.json"),
    M20_PORT=str(a.port),
    Logging__LogLevel__Default="Warning",
    PYTHONPATH=str(W / "generated"),
)


# Optional M20_DB is inherited from caller; create only the disposable probe table beforehand.
async def ready():
    c = W / "certs"
    credentials = grpc.ssl_channel_credentials(
        (c / "ca.crt").read_bytes(),
        (c / "agent.key").read_bytes(),
        (c / "agent.crt").read_bytes(),
    )
    async with grpc.aio.secure_channel(
        "localhost:" + str(a.port), credentials
    ) as channel:
        await asyncio.wait_for(channel.channel_ready(), 15)


with (E / "server.log").open("w") as log:
    server = subprocess.Popen(
        ["dotnet", str(W / "server/Probe.dll")],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        asyncio.run(ready())
        for script in ["client.py"] + (["commit_client.py"] if "M20_DB" in env else []):
            run(
                [
                    sys.executable,
                    str(P / script),
                    "--target",
                    "localhost:" + str(a.port),
                    "--certs",
                    str(W / "certs"),
                    "--evidence",
                    str(E),
                    "--label",
                    "local",
                ],
                script[:-3],
                env,
            )
    finally:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
print(
    json.dumps(
        {
            "status": "PASS",
            "evidence": str(E),
            "certificates": "Disposable private keys remain only in work/certs; never copy them into repo/report.",
        }
    )
)
