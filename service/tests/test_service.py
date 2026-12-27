import concurrent.futures
from contextlib import ExitStack, closing
from copy import deepcopy
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from roamloop_http.contracts import Fault, encode, parse_bindings
from roamloop_http.journal import Inbox
from roamloop_http.demo import (
    Fixture,
    binding,
    event,
    headers,
    request,
    running,
    demo,
    T0,
    T1,
    T2,
    SHOP,
)
from roamloop_http.webhook import serve, FIXTURE_SIGNING
from roamloop_http.provider import Reader


class Box(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.dir = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.file = self.dir / "queue.sqlite"
        self.tick = 1000.0
        self.i = Inbox(
            self.file, *parse_bindings(binding()), fixture=True, clock=lambda: self.tick, lease=10
        )
        self.f = Fixture()
        self.up = self.stack.enter_context(running(self.f.server()))
        self.url = self.stack.enter_context(
            running(serve(self.i, FIXTURE_SIGNING, mock_port=self.up))
        )

    def send(self, delivery="a", *, data=None, hh=None, topic="orders/cancelled"):
        raw = data if data is not None else event()
        return request(
            self.url,
            "POST",
            "/hooks/shopify",
            raw,
            hh if hh is not None else headers(raw, delivery, topic=topic),
        )

    def run_job(self):
        code, job = request(self.url, "POST", "/_test/run")
        self.assertEqual(code, 200)
        return job

    def read(self):
        code, s = request(self.url, "GET", "/_test/orders/501")
        self.assertEqual(code, 200)
        return s

    def why(self):
        return self.read()["result"]["reasons"]

    def verdict(self):
        self.run_job()
        return self.read()["result"]


class ReceiptTest(Box):
    def test_restart(self):
        info = demo("clear")
        self.assertEqual(info["receipts"], ["queued", "duplicate"])
        self.assertTrue(info["observation"]["result"]["cancel_clear"])
        self.assertEqual(info["reads"], ["shop", "warehouse"] * 2)

    def test_sign_exact_bytes(self):
        raw = event()
        self.assertEqual(self.send(data=raw + b"\n", hh=headers(raw))[0], 401)
        self.assertEqual(self.send(data=raw + b"\n"), (200, {"receipt": "queued"}))
        self.assertEqual(self.send()[0], 409)
        self.assertEqual(self.f.calls, [])

    def test_no_client_auth_redirects(self):
        self.assertEqual(request(self.url, "POST", "/hooks/shopify?target=other")[0], 404)
        self.assertEqual(request(self.url, "GET", "/hooks/shopify")[0], 404)
        h = headers(event())
        cases = [
            ("X-Shopify-Topic", "orders/create", 400),
            ("X-Shopify-Shop-Domain", "other.myshopify.com", 403),
            ("X-Shopify-API-Version", "2022-01", 400),
            ("X-Shopify-Webhook-Id", "a,b", 400),
            ("Content-Type", "text/plain", 415),
            ("Content-Encoding", "deflate", 400),
            ("X-Shopify-Hmac-Sha256", "incorrect", 401),
            ("Content-Length", "12000000", 413),
        ]
        for key, value, status in cases:
            with self.subTest(key=key):
                self.assertEqual(self.send(hh={**h, key: value})[0], status)
        self.assertEqual(self.run_job()["phase"], "idle")

    def test_duplicate_header(self):
        c = http.client.HTTPConnection("127.0.0.1", self.url)
        self.addCleanup(c.close)
        raw = event()
        c.putrequest("POST", "/hooks/shopify")
        for k, v in headers(raw).items():
            c.putheader(k, v)
        c.putheader("X-Shopify-Webhook-Id", "second")
        c.putheader("Content-Length", str(len(raw)))
        c.endheaders(raw)
        self.assertEqual(c.getresponse().status, 400)
        self.assertEqual(self.read()["phase"], "absent")

    def test_bad_payloads(self):
        r = event()
        for body in [
            b"{",
            b"[]",
            b'{"id":1,"id":501}',
            b"null",
            r.replace(b'"id":501', b'"id":true'),
            r.replace(b"Order/501", b"Order/502"),
            r.replace(T1.encode(), b"no-zone"),
            event(cancelled=None),
            r.replace(b'"id":501', b'"id":1.0'),
            r.replace(b'"id":501', b'"id":NaN'),
        ]:
            self.assertEqual(self.send(data=body)[0], 400, body)
        self.assertEqual(self.read()["phase"], "absent")

    def test_unmapped(self):
        self.assertEqual(self.send(data=event(order=999)), (200, {"receipt": "unmapped"}))
        self.assertEqual(self.run_job()["phase"], "idle")
        self.assertEqual(self.f.calls, [])

    def test_zero_retained_payload(self):
        token = "synthetic-never-store-token"
        data = encode(dict(json.loads(event()), customer={"private": token})).encode()
        self.f.warehouse["recipient"] = {"private": token}
        self.send(token, data=data)
        self.assertNotIn(token, str(self.verdict()))
        self.assertNotIn(token.encode(), self.file.read_bytes())
        self.assertEqual(self.file.stat().st_mode & 0o077, 0)

    def test_duplicates_concurrently(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            rows = list(ex.map(self.send, ["one"] * 12))
        self.assertEqual(rows.count((200, dict(receipt="queued"))), 1)
        self.assertEqual(rows.count((200, dict(receipt="duplicate"))), 11)
        self.assertEqual(self.read()["generation"], 1)

    def test_ack_follows_commit(self):
        with closing(sqlite3.connect(self.file)) as lock, lock:
            lock.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.send()[0], 503)
        self.assertEqual(self.send(), (200, {"receipt": "queued"}))

    def test_supersede_during_live_read(self):
        entered = threading.Event()
        unlock = threading.Event()

        def hook(*unused):
            entered.set()
            if not unlock.wait(5):
                raise RuntimeError()

        self.f.hook = hook
        self.send()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            task = ex.submit(self.run_job)
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.send("b", data=event(at=T2))[0], 200)
                self.assertIsNone(self.read()["result"])
            finally:
                unlock.set()
            self.assertEqual(task.result(timeout=5)["phase"], "superseded")
        self.assertFalse(self.verdict()["cancel_clear"])
        self.assertIn("shop_behind_event", self.why())

    def test_event_id_shared_newer_first(self):
        self.send("a", data=event(at=T2))
        self.send("b", data=event(at=T1))
        self.assertEqual(self.read()["generation"], 2)
        self.assertFalse(self.verdict()["cancel_clear"])
        self.assertIn("shop_behind_event", self.why())

    def test_expired_worker_cannot_publish(self):
        self.send()
        first = self.i.claim()
        self.assertIsNone(self.i.claim())
        self.tick += 11
        later = self.i.claim()
        self.assertNotEqual(first.ticket, later.ticket)
        self.assertEqual(self.i.finish(first, {}, {}), "lease_lost")
        self.assertEqual(self.read()["phase"], "checking")

    def test_mode_and_manifest_isolation(self):
        with self.assertRaisesRegex(Fault, "db_scope_changed"):
            Inbox(self.file, *parse_bindings(binding()))
        config = json.loads(binding())
        config["orders"][0]["warehouse_order"] = 44
        with self.assertRaisesRegex(Fault, "db_scope_changed"):
            Inbox(self.file, *parse_bindings(encode(config).encode()), fixture=True)
        live = Inbox(self.dir / "other.sqlite", *parse_bindings(binding()))
        with running(serve(live, b"another-synthetic-value")) as p:
            self.assertEqual(request(p, "GET", "/_test/orders/501")[0], 404)
            self.assertEqual(request(p, "POST", "/_test/run")[0], 404)
            self.assertEqual(
                request(p, "POST", "/hooks/shopify", event(), headers(event()))[0], 401
            )

    def test_reader_credentials(self):
        with self.assertRaisesRegex(Fault, "fixture_only"):
            Reader(SHOP, 71, "private-value", "fake", local_port=self.up)
        self.assertNotIn("private-value", repr(Reader(SHOP, 71, "private-value", "fake")))
        with self.assertRaisesRegex(Fault, "bad_shop"):
            Reader("other.example.org", 71, "x", "y")


class EvidenceTest(Box):
    def test_missing_holds_field(self):
        del self.f.shop["data"]["order"]["fulfillmentOrders"]["nodes"][0]["fulfillmentHolds"]
        self.send()
        self.assertEqual(self.verdict()["outcome"], "review")

    def test_hidden_then_returns(self):
        fos = self.f.shop["data"]["order"]["fulfillmentOrders"]["nodes"]
        held = fos.pop()
        self.send()
        self.assertIn("fulfillment_set_changed", self.verdict()["reasons"])
        fos.append(held)
        self.send("next")
        self.assertIn("previous_scope_change", self.verdict()["reasons"])

    def test_swap(self):
        state = demo("swap")["observation"]["result"]
        self.assertEqual(state["reasons"], ["inventory_changed"])
        self.assertEqual(
            [x["observed"] - x["expected"] for x in state["shipments"][1]["items"]], [-1, 1]
        )

    def test_mixed_status(self):
        f = demo("split")["observation"]["result"]
        self.assertFalse(f["cancel_clear"])
        self.assertEqual(f["completed_seen"], [12])

    def test_partial_and_expanded(self):
        self.f.warehouse["shipments"].append(deepcopy(self.f.warehouse["shipments"][0]))
        self.f.warehouse["shipments"][2]["id"] = 13
        self.send()
        self.assertIn("shipment_set_changed", self.verdict()["reasons"])
        self.f.warehouse["shipments"].pop()
        self.send("again")
        self.assertIn("previous_entity_missing", self.verdict()["reasons"])

    def test_movement_sticky(self):
        def switching(source, args, data, n):
            if n == 2:
                p = deepcopy(data)
                p["shipments"][1]["status"] = "Completed"
                return 200, p, {}

        self.f.hook = switching
        self.send()
        self.assertIn("movement_during_read", self.verdict()["reasons"])
        self.tick += 12
        self.assertIn("completion_seen", self.verdict()["reasons"])

    def test_remaining_hold(self):
        fo = self.f.shop["data"]["order"]["fulfillmentOrders"]["nodes"][0]
        fo["fulfillmentHolds"] = [{"id": f"gid://shopify/FulfillmentHold/{i}"} for i in (84, 85)]
        self.send()
        self.assertEqual(self.verdict()["store_holds"][0]["ids"], [84, 85])
        fo["fulfillmentHolds"].pop()
        fo["updatedAt"] = T2
        self.send("next")
        self.assertIn("store_hold_remaining", self.verdict()["reasons"])

    def test_late_to_ok(self):
        item = self.f.warehouse["shipments"][1]
        item["last_update_at"] = T0
        self.send()
        self.assertIn("warehouse_before_trigger", self.verdict()["reasons"])
        self.assertEqual(self.run_job()["phase"], "idle")
        item["last_update_at"] = T2
        self.tick += 6
        self.assertTrue(self.verdict()["cancel_clear"])

    def test_watermark(self):
        self.send()
        self.assertTrue(self.verdict()["cancel_clear"])
        item = self.f.warehouse["shipments"][0]
        item["last_update_at"] = T1
        self.send("again")
        self.assertIn("clock_regression", self.verdict()["reasons"])
        item["last_update_at"] = T2
        item["status"] = "Processing"
        self.send("last")
        self.assertIn("same_clock_different_facts", self.verdict()["reasons"])

    def test_mismatched_remaining(self):
        self.f.shop["data"]["order"]["fulfillmentOrders"]["nodes"][1]["lineItems"]["nodes"][0][
            "remainingQuantity"
        ] = 1
        self.send()
        self.assertIn("store_units_remaining", self.verdict()["reasons"])

    def test_order_product_disagreement(self):
        self.f.warehouse["products"] = [{"id": 401, "quantity": 4}]
        self.send()
        self.assertIn("warehouse_order_units_changed", self.verdict()["reasons"])

    def test_bad_numeric_types(self):
        self.f.warehouse["shipments"][1]["products"][0]["inventory_items"][0]["quantity"] = True
        self.send()
        self.assertIn("invalid_integer", self.verdict()["reasons"])

    def test_changed_channel(self):
        self.f.warehouse["channel"]["id"] = 1
        self.send()
        self.assertEqual(self.verdict()["reasons"], ["wrong_channel"])

    def test_duplicate_shipment(self):
        self.f.warehouse["shipments"].append(self.f.warehouse["shipments"][0])
        self.send()
        self.assertIn("duplicate_shipment", self.verdict()["reasons"])

    def test_binding_positive(self):
        self.assertEqual(
            json.loads(binding()),
            json.loads(
                (Path(__file__).resolve().parents[1] / "examples" / "bindings.json").read_bytes()
            ),
        )
        for col in ("fo", "product", "qty"):
            b = json.loads(binding())
            b["orders"][0]["allocations"][0][col] = False
            with self.assertRaises(Fault):
                parse_bindings(encode(b).encode())

    def test_open_cannot_clear(self):
        other = Fixture("open")
        self.f.shop, self.f.warehouse = other.shop, other.warehouse
        self.send(data=event(cancelled=None), topic="orders/updated")
        self.assertEqual(self.verdict()["outcome"], "observed_only")
        self.assertFalse(self.read()["result"]["cancel_clear"])
