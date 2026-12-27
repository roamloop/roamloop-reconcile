"""One real process kill and a real 180s lease. Requires MCP 2.4.1 and POSIX.
Run from service/ via python -B -m examples.restart. All HTTP stays on loopback.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from mcp import Client, StdioServerParameters
from roamloop_http.demo import Fixture, event, headers, request, running


@contextmanager
def process(files, port):
    with subprocess.Popen(
        [
            sys.executable,
            "-EB",
            "-m",
            "roamloop_http",
            "serve",
            *files,
            "--port",
            "0",
            "--mock-port",
            str(port),
        ],
        env={"PATH": os.defpath},
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        try:
            yield child, json.loads(child.stdout.readline())["port"]
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=6)


async def example():
    if os.name != "posix" or not __debug__:
        raise RuntimeError("Use a POSIX host, without Python optimization")
    paths = ["--bindings", "examples/bindings.json"]
    checkpoint = threading.Event()
    release = threading.Event()

    def slow(_, args, data, n):
        if n == 3:
            checkpoint.set()
            release.wait(timeout=10)

    old = Fixture("split", hook=slow)
    new = Fixture("clear")
    snapshots = []
    with (
        tempfile.TemporaryDirectory() as folder,
        running(old.server()) as one,
        running(new.server()) as two,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        paths.extend(["--db", str(Path(folder) / "store.sqlite")])
        server = StdioServerParameters(
            command=sys.executable, args=["-EB", "-m", "roamloop_http", "mcp", "--fixture", *paths]
        )
        with process(paths, one) as (child, port):
            raw = event()
            assert request(port, "POST", "/hooks/shopify", raw, headers(raw, "split")) == (
                200,
                {"receipt": "queued"},
            )
            pending = executor.submit(request, port, "POST", "/_test/run")
            assert checkpoint.wait(timeout=5)
            child.kill()
            assert child.wait(timeout=4) == -9
            killed = time.monotonic()
            release.set()
            assert pending.exception(timeout=7) is not None

        async with Client(server, read_timeout_seconds=10) as client:

            async def read(phase, generation):
                result = await client.call_tool("order_status", {"order_id": "501"})
                view = result.structured_content
                assert not result.is_error and json.loads(result.content[0].text) == view
                assert view["phase"] == phase and view["generation"] == generation
                assert view["completed_scope"] == "order_history"
                assert view["completed_seen"] == ["12"] and not view["cancel_clear"]
                if phase != "done":
                    assert view["outcome"] is None and view["checked_at"] is None
                    assert view["shipments"] == []
                snapshots.append(
                    dict(
                        phase=phase,
                        generation=generation,
                        elapsed=round(time.monotonic() - killed, 3),
                        completed_seen=view["completed_seen"],
                        cancel_clear=view["cancel_clear"],
                        reasons=view["reasons"],
                    )
                )
                print(json.dumps(snapshots[-1]), flush=True)
                return view

            await read("checking", 1)
            with process(paths, two) as (_, port):

                def tick():
                    code, job = request(port, "POST", "/_test/run")
                    assert code == 200
                    return job["phase"]

                assert tick() == "idle"
                assert request(
                    port, "POST", "/hooks/shopify", raw, headers(raw, "new-receipt")
                ) == (200, {"receipt": "queued"})
                await read("waiting", 2)
                assert tick() == "idle" and not new.calls
                await asyncio.sleep(max(0, 181 - (time.monotonic() - killed)))
                assert tick() == "done" and len(new.calls) == 4
                view = await read("done", 2)
                assert {"completion_seen", "interrupted_read"} <= set(view["reasons"])
                assert view["outcome"] == "review"


if __name__ == "__main__":
    asyncio.run(example())
