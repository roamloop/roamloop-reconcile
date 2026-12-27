import copy
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from roamloop_http.contracts import Fault, parse_bindings
from roamloop_http.provider import Reader
from roamloop_http.demo import (
    Fixture,
    SHOP,
    T2,
    binding,
    running,
    page,
    line,
    request,
    event,
    headers,
)


class Protocol(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.f = Fixture()
        self.port = self.stack.enter_context(running(self.f.server()))
        self.reader = Reader(SHOP, 71, "fixture-shop", "fixture-wms", local_port=self.port)
        self.link = parse_bindings(binding())[1][501]

    def test_pagination(self):
        def hook(source, variables, original, count):
            raw = copy.deepcopy(original)
            order = raw["data"]["order"]
            a, b = order["fulfillmentOrders"]["nodes"]
            if variables["lineAfter"]:
                self.assertEqual(variables, {"id": a["id"], "lineAfter": "more-units"})
                a["lineItems"] = page([line(313, 53, 2)])
                return 200, {"data": {"fulfillmentOrder": a}}, {}
            if variables["after"] is None:
                a["lineItems"]["pageInfo"] = dict(hasNextPage=True, endCursor="more-units")
                order["fulfillmentOrders"] = page([a], "more-orders")
            else:
                self.assertEqual(variables["after"], "more-orders")
                order["fulfillmentOrders"] = page([b])
            return 200, raw, {}

        self.f.hook = hook
        v = self.reader.store(self.link)
        self.assertEqual(set(v["lines"]), {311, 312, 313})
        self.assertEqual(len(self.f.calls), 3)

    def test_no_pagination_guess(self):
        self.f.shop["data"]["order"]["fulfillmentOrders"].pop("pageInfo")
        with self.assertRaises(Fault):
            self.reader.store(self.link)

    def test_no_repeat_cursor(self):
        self.f.shop["data"]["order"]["fulfillmentOrders"]["pageInfo"] = dict(
            hasNextPage=True, endCursor="same"
        )
        self.f.hook = lambda *args: None
        with self.assertRaisesRegex(Fault, "bad_pagination"):
            self.reader.store(self.link)
        self.assertEqual(len(self.f.calls), 2)

    def test_check_order_across_pages(self):
        def hook(source, args, raw, n):
            b = copy.deepcopy(raw)
            data = b["data"]["order"]
            if n == 2:
                data["updatedAt"] = T2
            else:
                data["fulfillmentOrders"]["pageInfo"] = dict(hasNextPage=True, endCursor="next")
            return 200, b, {}

        self.f.hook = hook
        with self.assertRaisesRegex(Fault, "shop_changed_during_read"):
            self.reader.store(self.link)

    def test_wms_tenant_check(self):
        self.f.warehouse["shipments"][0]["order_id"] = 900
        with self.assertRaisesRegex(Fault, "foreign_shipment"):
            self.reader.warehouse(self.link)

    def test_wrong_fo_id(self):
        self.f.shop["data"]["order"]["fulfillmentOrders"]["nodes"][0]["order"]["id"] = (
            "gid://shopify/Order/94"
        )
        with self.assertRaisesRegex(Fault, "foreign_fulfillment"):
            self.reader.store(self.link)

    def test_redirects_clocks_and_limits(self):
        for code, reply, hdrs, expected, retry in [
            (200, self.f.shop, {"X-Shopify-API-Version": "2028-01"}, "api_version_changed", False),
            (200, b'{"data":{},"data":{}}', {}, "duplicate_keys", False),
            (200, b"x" * (4 * 1024 * 1024 + 1), {}, "oversize_reply", False),
            (302, b"", {"Location": "/other"}, "redirect_refused", False),
            (403, b"", {}, "read_access", False),
            (429, b"", {"Retry-After": "7"}, "provider_busy", True),
            (503, b"", {}, "provider_busy", True),
            (200, self.f.shop, {"Content-Type": "text/plain"}, "reply_type", False),
            (
                200,
                {**self.f.shop, "errors": [{"extensions": {"code": "THROTTLED"}}]},
                {},
                "graphql_busy",
                True,
            ),
            (
                200,
                {**self.f.shop, "errors": [{"message": "no access"}]},
                {},
                "graphql_errors",
                False,
            ),
        ]:
            with self.subTest(code=code, expected=expected):
                self.f.hook = lambda *xs: (code, reply, hdrs)
                with self.assertRaisesRegex(Fault, expected) as cm:
                    self.reader.store(self.link)
                self.assertEqual(cm.exception.retry, retry)
                if code == 429:
                    self.assertEqual(cm.exception.delay, 7)

    def test_closed_route(self):
        with self.assertRaisesRegex(Fault, "unknown_query"):
            self.reader.graph("mutation { never }", {})
        self.assertEqual(self.f.calls, [])

    def test_two_processes_and_recovery(self):
        root = Path(__file__).resolve().parents[1]
        folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        base = [sys.executable, "-EB", "-m", "roamloop_http"]
        files = ["--db", str(folder / "e.db"), "--bindings", "examples/bindings.json"]
        env = {"PATH": os.defpath, "LANG": "C", "LC_ALL": "C"}

        @contextmanager
        def server():
            with subprocess.Popen(
                base + ["serve", *files, "--port", "0", "--mock-port", str(self.port)],
                cwd=root,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as p:
                try:
                    info = json.loads(p.stdout.readline())
                    self.assertEqual(info["mode"], "fixture")
                    yield info["port"]
                finally:
                    p.kill()
                    p.wait(timeout=3)

        with server() as addr:
            self.assertEqual(
                request(addr, "POST", "/hooks/shopify", event(), headers(event()))[1],
                dict(receipt="queued"),
            )
            self.assertEqual(self.f.calls, [])
        with server() as p1, server() as p2:
            self.assertEqual(request(p1, "POST", "/_test/run")[1]["phase"], "done")
            self.assertEqual(request(p2, "POST", "/_test/run")[1]["phase"], "idle")
            self.assertTrue(request(p2, "GET", "/_test/orders/501")[1]["result"]["cancel_clear"])
        local = subprocess.run(
            base + ["show", *files, "--order", "501", "--fixture"],
            cwd=root,
            env=env,
            timeout=5,
            capture_output=True,
        )
        self.assertEqual(local.returncode, 0)
        self.assertTrue(json.loads(local.stdout)["result"]["cancel_clear"])
        self.assertEqual(len(self.f.calls), 4)
