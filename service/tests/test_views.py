"""The read surface must follow current evidence, never the last successful job."""

import asyncio
import hashlib
from importlib.util import find_spec
import json
from pathlib import Path
import sqlite3
import sys
import time
import unittest

from .test_service import Box
from roamloop_http.views import query
from roamloop_http.contracts import Fault, parse_bindings
from roamloop_http.demo import binding, request, running
from roamloop_http.journal import Inbox
from roamloop_http.webhook import serve, FIXTURE_SIGNING

HERE = Path(__file__).resolve().parents[1]


class LiveViews(Box):
    def view(self):
        return Inbox(
            self.file,
            *parse_bindings(binding()),
            clock=lambda: self.tick,
            fixture=True,
            readonly=True,
        )

    def test_checkpoint_visible_before_a_verdict_and_across_generations(self):
        v = self.view()
        self.send()
        job = self.i.claim()
        job.memory["completed"] = [12]
        self.assertEqual(query(v, "order_status", order_id=501)["completed_seen"], [])
        self.i.checkpoint(job)
        for gen, phase in enumerate(("checking", "waiting"), start=1):
            if gen == 2:
                self.send("superseding")
            row = query(v, "order_status", order_id=501)
            self.assertEqual((row["phase"], row["generation"]), (phase, gen))
            self.assertEqual(row["completed_scope"], "order_history")
            self.assertEqual(row["completed_seen"], ["12"])
            self.assertEqual(row["completed_count"], 1)
            self.assertEqual(row["shipment_count"], 0)
            self.assertIsNone(row["checked_at"])
            self.assertIsNone(row["outcome"])
            self.assertFalse(row["cancel_clear"])
            self.assertIsNone(v.show(501)["result"])
            self.assertEqual(v.show(501)["historical_completed"], [12])
            self.assertFalse(query(v, "check_cancel_clear", order_id=501)["cancel_clear"])

    def test_history_has_an_independent_bound(self):
        self.send()
        job = self.i.claim()
        job.memory["completed"] = list(range(101, 127))
        self.i.checkpoint(job)
        status = query(self.view(), "order_status", order_id=501)
        self.assertEqual(status["completed_count"], 26)
        self.assertEqual(status["completed_seen"], [str(x) for x in range(101, 126)])
        self.assertTrue(status["truncated"])
        self.assertFalse(status["cancel_clear"])

    def test_read_only_held_after_reopen(self):
        view = self.view()
        with self.assertRaisesRegex(Fault, "read_only"):
            view.enqueue(501)
        with view.db() as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM jobs")
        self.assertFalse(query(view, "check_cancel_clear", order_id=501)["cancel_clear"])

    def test_order_snapshot_is_not_a_permanent_permission(self):
        self.send()
        self.assertTrue(self.verdict()["cancel_clear"])
        self.assertFalse(
            query(self.view(), "check_cancel_clear", order_id=501, expected_generation=2)[
                "cancel_clear"
            ]
        )
        self.tick += 299
        self.assertTrue(query(self.view(), "order_status", order_id=501)["cancel_clear"])
        self.tick += 1
        self.assertIn("expired_observation", self.why())
        self.assertFalse(query(self.view(), "check_cancel_clear", order_id=501)["cancel_clear"])
        self.assertEqual(len(query(self.view(), "list_reviews")["reviews"]), 1)
        self.tick -= 301
        self.assertFalse(self.read()["result"]["cancel_clear"])

    def test_query_busy_recovery_and_cas(self):
        v = self.view()
        self.send()
        self.assertTrue(self.verdict()["cancel_clear"])
        self.assertEqual(query(v, "list_reviews")["reviews"], [])
        self.send("next")
        self.assertFalse(query(v, "order_status", order_id="501")["cancel_clear"])
        self.f.hook = lambda *args: (429, {}, {"Retry-After": "4"})
        self.assertEqual(self.run_job()["phase"], "retry")
        self.assertEqual(
            query(v, "check_cancel_clear", order_id=501)["reasons"], ["provider_busy", "retry"]
        )
        self.f.hook = None
        self.tick += 5
        self.assertTrue(self.verdict()["cancel_clear"])
        self.assertFalse(
            query(v, "check_cancel_clear", order_id=501, expected_generation=1)["cancel_clear"]
        )
        self.assertTrue(
            query(v, "check_cancel_clear", order_id=501, expected_generation=2)["cancel_clear"]
        )

    def test_private_listener_and_public_liveness(self):
        with self.assertRaisesRegex(Fault, "listener_scope"):
            serve(self.i, FIXTURE_SIGNING, mock_port=self.up, listen="0.0.0.0")
        live = Inbox(self.dir / "live.sqlite", *parse_bindings(binding()))
        with running(serve(live, b"local-loopback-example")) as p:
            for dest in (self.url, p):
                self.assertEqual(request(dest, "GET", "/healthz"), (200, {"ok": True}))
            for path in (
                "/_test/run",
                "/_test/orders/501",
                "/_test/",
                "/orders/501",
                "/healthz?db=yes",
            ):
                for method in ("GET", "POST"):
                    self.assertEqual(request(p, method, path), (404, {"error": "not_found"}))

    def test_queue_paging(self):
        self.send()
        self.assertTrue(self.verdict()["cancel_clear"])
        v = self.view()
        self.assertEqual(
            query(v, "list_reviews", limit=1), dict(reviews=[], scanned=1, next_after_order_id=None)
        )
        self.assertEqual(query(v, "list_reviews", limit=1, after_order_id="501")["scanned"], 0)
        self.send("next")
        owner = self.i.claim()
        self.assertEqual(query(v, "list_reviews")["reviews"][0]["phase"], "checking")
        self.assertFalse(query(v, "order_status", order_id=501)["cancel_clear"])
        self.assertEqual(owner.generation, 2)

    @unittest.skipUnless(find_spec("mcp"), "Install the mcp extra to run stdio")
    def test_real_stdio_two_clients(self):
        from mcp import Client, MCPError, StdioServerParameters

        self.tick = time.time()

        def client():
            return Client(
                StdioServerParameters(
                    command=sys.executable,
                    cwd=HERE,
                    args=[
                        "-EB",
                        "-m",
                        "roamloop_http",
                        "mcp",
                        "--fixture",
                        "--db",
                        str(self.file),
                        "--bindings",
                        "examples/bindings.json",
                    ],
                ),
                read_timeout_seconds=15,
            )

        async def call(c, name, **args):
            r = await c.call_tool(name, args)
            self.assertFalse(r.is_error, r.content)
            self.assertEqual(json.loads(r.content[0].text), r.structured_content)
            return r.structured_content

        async def run():
            async with client() as c:
                schemas = (await c.list_tools()).tools
                self.assertEqual(
                    {s.name for s in schemas},
                    {"list_reviews", "check_cancel_clear", "order_status"},
                )
                for schema in schemas:
                    self.assertTrue(schema.annotations.read_only_hint)
                    self.assertFalse(schema.input_schema["additionalProperties"])
                self.assertEqual((await call(c, "order_status", order_id=501))["phase"], "absent")
                self.send()
                self.assertEqual((await call(c, "list_reviews"))["reviews"][0]["phase"], "waiting")
                self.assertTrue(self.verdict()["cancel_clear"])
                ok = await call(c, "check_cancel_clear", order_id="501", expected_generation=1)
                self.assertTrue(ok["cancel_clear"])
                self.send("second")
                self.assertFalse(
                    (await call(c, "check_cancel_clear", order_id=501))["cancel_clear"]
                )
                self.f.hook = lambda *_: (429, {}, {"Retry-After": "3"})
                self.run_job()
                self.assertEqual((await call(c, "order_status", order_id=501))["phase"], "retry")
                self.send("third")
                self.f.hook = None
                self.assertTrue(self.verdict()["cancel_clear"])
                prior = hashlib.sha256(self.file.read_bytes()).hexdigest()
                async with client() as other:
                    self.assertFalse(
                        (
                            await call(
                                other, "check_cancel_clear", order_id=501, expected_generation=1
                            )
                        )["cancel_clear"]
                    )
                    self.assertTrue(
                        (
                            await call(
                                other, "check_cancel_clear", order_id=501, expected_generation=3
                            )
                        )["cancel_clear"]
                    )
                    self.assertEqual(
                        (await call(c, "order_status", order_id=501))["shipment_count"], 2
                    )
                    for args in (
                        dict(order_id=502),
                        dict(order_id=501, db="new"),
                        dict(order_id=True),
                        dict(order_id="0501"),
                        dict(order_id=1 << 63),
                        dict(order_id=501.0),
                    ):
                        r = await other.call_tool("order_status", args)
                        self.assertTrue(r.is_error)
                        self.assertFalse(json.loads(r.content[0].text)["cancel_clear"])
                    with self.assertRaises(MCPError):
                        await other.call_tool("recheck", {})
                self.assertEqual(prior, hashlib.sha256(self.file.read_bytes()).hexdigest())

        asyncio.run(run())
