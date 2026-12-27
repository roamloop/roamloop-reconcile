"""The deployment entry point is tested without any provider credentials."""

import asyncio
from importlib.util import find_spec
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from roamloop_http.contracts import Fault, parse_bindings
from roamloop_http.ingress import application
from roamloop_http.demo import event, headers, binding, request
from roamloop_http.journal import Inbox
from roamloop_http.webhook import FIXTURE_SIGNING

BASE = Path(__file__).resolve().parents[1]
EXAMPLE = b"local-ingress-fixture-only"


class Ingress(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "inbox.sqlite"
        self.live = Inbox(self.path, *parse_bindings(binding()))

    def test_mock_forbidden(self):
        with self.assertRaisesRegex(Fault, "mode_mismatch"):
            application(self.live, FIXTURE_SIGNING)
        test = Inbox(self.path.with_name("test.sqlite"), *parse_bindings(binding()), fixture=True)
        with self.assertRaisesRegex(Fault, "mode_mismatch"):
            application(test, EXAMPLE)

    def test_chunked_body_and_duplicate_header(self):
        app = application(self.live, EXAMPLE)
        raw = event()
        hh = {**headers(raw, secret=EXAMPLE), "Content-Length": str(len(raw))}
        fields = [(k.lower().encode(), v.encode()) for k, v in hh.items()]

        async def exercise(pairs):
            messages = []
            stream = iter(
                [
                    dict(type="http.request", body=raw[:2], more_body=True),
                    dict(type="http.request", body=raw[2:]),
                ]
            )

            async def read():
                return next(stream)

            async def write(x):
                messages.append(x)

            await app(
                dict(type="http", method="POST", path="/hooks/shopify", headers=pairs), read, write
            )
            return messages[0]["status"], json.loads(messages[-1]["body"])

        self.assertEqual(asyncio.run(exercise(fields)), (200, {"receipt": "queued"}))
        self.assertEqual(
            asyncio.run(exercise(fields + [fields[-1]])), (400, {"error": "invalid_header"})
        )
        self.assertEqual(self.live.show(501)["generation"], 1)

    @unittest.skipUnless(find_spec("uvicorn"), "Install the ingress extra to run process tests")
    def test_asgi_process(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            p = s.getsockname()[1]
        with subprocess.Popen(
            [
                sys.executable,
                "-EB",
                "-m",
                "roamloop_http",
                "serve",
                "--asgi",
                "--bindings",
                "examples/bindings.json",
                "--db",
                str(self.path),
                "--port",
                str(p),
            ],
            cwd=BASE,
            env={"PATH": os.defpath, "SHOPIFY_WEBHOOK_SECRET": EXAMPLE.decode()},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as worker:
            try:
                for _ in range(150):
                    self.assertIsNone(worker.poll())
                    try:
                        reply = request(p, "GET", "/healthz")
                        break
                    except OSError:
                        time.sleep(0.025)
                else:
                    self.fail("ingress unavailable")
                self.assertEqual(reply, (200, {"ok": True}))
                self.assertEqual(request(p, "POST", "/_test/run")[0], 404)
                self.assertEqual(request(p, "GET", "/_test/orders/501")[0], 404)
                raw = event()
                self.assertEqual(request(p, "POST", "/hooks/shopify", raw, headers(raw))[0], 401)
                for receipt in ("queued", "duplicate"):
                    self.assertEqual(
                        request(p, "POST", "/hooks/shopify", raw, headers(raw, secret=EXAMPLE)),
                        (200, dict(receipt=receipt)),
                    )
                self.assertEqual(self.live.show(501)["phase"], "waiting")
            finally:
                worker.terminate()
                out, err = worker.communicate(timeout=8)
                for value in (
                    EXAMPLE,
                    b"orders/501",
                    b"delivery-A",
                    raw if "raw" in locals() else b"no-key",
                ):
                    self.assertNotIn(value, out + err)
