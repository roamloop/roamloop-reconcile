"""Run the local checks without inherited credentials. Invoke as a separate Python process."""

import argparse
import os
import socket
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk", action="store_true", help="also require and test both SDKs")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    sys.path[:0] = [str(root), str(root.parent / "simulator")]
    sys.dont_write_bytecode = True
    attempts = []

    def offline(event, fields):
        if event.startswith("socket.get") or (
            event in ("socket.bind", "socket.connect", "socket.sendto")
            and fields[0].family in (socket.AF_INET, socket.AF_INET6)
        ):
            attempts.append(event)
            raise PermissionError("Networking disabled during verification")

    sys.addaudithook(offline)
    with tempfile.TemporaryDirectory() as home:
        os.environ.clear()
        os.environ.update(
            HOME=home,
            PATH=os.defpath,
            FASTMCP_ENV_FILE=os.devnull,
            FASTMCP_CHECK_FOR_UPDATES="off",
            GRADIO_ANALYTICS_ENABLED="False",
            HF_HUB_DISABLE_TELEMETRY="1",
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            DO_NOT_TRACK="1",
        )
        if args.sdk and any(not find_spec(name) for name in ("openenv", "verifiers")):
            parser.error("Install requirements-sdk.txt in a separate training environment")
        pattern = "test_*.py" if args.sdk else "test_*core.py"
        tests = unittest.defaultTestLoader.discover(str(root / "tests"), pattern=pattern)
        result = unittest.TextTestRunner(verbosity=2).run(tests)
        if attempts:
            raise SystemExit(f"Blocked network attempts {len(attempts)}")
        if not result.wasSuccessful() or result.skipped or not result.testsRun:
            raise SystemExit(1)
        print("No Python socket network attempts observed.")


if __name__ == "__main__":
    main()
