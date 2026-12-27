"""Offline smoke checks. Only the loopback fixtures start listeners."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def manifest(folder):
    record = folder / "SHA256SUMS"
    for line in record.read_text().splitlines():
        digest, name = line.split("  ", 1)
        item = folder / name
        if (
            not item.resolve().is_relative_to(folder)
            or item.is_symlink()
            or hashlib.sha256(item.read_bytes()).hexdigest() != digest
        ):
            raise SystemExit(f"Changed release file {name}")


def main():
    a = argparse.ArgumentParser()
    a.add_argument(
        "--sdk-python", type=Path, help="MCP, ingress and simulator environment"
    )
    a.add_argument(
        "--training-python",
        type=Path,
        help="separate OpenEnv and verifiers environment",
    )
    a.add_argument(
        "--hashes",
        action="store_true",
        help="also check distributed SHA256SUMS before testing",
    )
    args = a.parse_args()
    if args.hashes:
        manifest(ROOT)
        manifest(ROOT / "simulator")
    with tempfile.TemporaryDirectory() as folder:
        env = {
            "HOME": folder,
            "PATH": os.defpath,
            "TMPDIR": folder,
            "NO_COLOR": "1",
            "HF_HUB_OFFLINE": "1",
            "HF_DATASETS_OFFLINE": "1",
        }

        def run(where, python, *cmd, output=False):
            return subprocess.run(
                [str(python), "-EB", *cmd],
                cwd=ROOT / where,
                env=env,
                check=True,
                stdout=subprocess.PIPE if output else None,
                timeout=180,
            ).stdout

        runtime = args.sdk_python.absolute() if args.sdk_python else sys.executable
        training = (
            args.training_python.absolute() if args.training_python else sys.executable
        )
        if args.sdk_python:
            run("service", runtime, "-c", "import uvicorn,mcp,openenv")
        run(
            "service",
            runtime,
            "-m",
            "unittest",
            "discover",
            "-s",
            "tests",
            "-t",
            ".",
            "-q",
        )
        reply = json.loads(run("service", runtime, "examples/exercise.py", output=True))
        if reply["result"]["cancel_clear"] is not True:
            raise SystemExit("Unexpected fixture result")
        run("simulator", runtime, "-m", "unittest", "discover", "-s", "tests", "-q")
        run(
            "training",
            training,
            "verify.py",
            *(["--sdk"] if args.training_python else []),
        )
    print("Local checks passed. No model or merchant account is needed.")


if __name__ == "__main__":
    main()
