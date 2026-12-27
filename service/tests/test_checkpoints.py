"""Symmetric failure handling at boundaries between authoritative replies."""

from copy import deepcopy
import json
from .test_service import Box
from roamloop_http.contracts import Fault, encode, instant, parse_bindings
from roamloop_http.demo import binding, event, page, snapshots, T1, T2
from roamloop_http.provider import unpack


class Checkpoints(Box):
    def test_submicrosecond_order(self):
        at = T1.replace("00Z", "00.0000001Z")
        self.assertGreater(instant(at), instant(T1))
        self.assertEqual(instant(at), instant("2026-07-02T17:11:00.000000100+02:00"))
        self.send(data=event(at=at))
        self.assertIn("shop_behind_event", self.verdict()["reasons"])
        for v in ("20260702T15:11:00Z", T1[:-1] + ".1234567891Z", T1[:-1] + "+10:65"):
            with self.assertRaises(Fault):
                instant(v)

    def test_ambiguous_shop_parent(self):
        for keep in ("fo", "fo_line", "order_line", "none"):
            data = json.loads(binding())
            new = deepcopy(data["orders"][0])
            new.update(order=502, warehouse_order=9011)
            for piece in new["allocations"]:
                for field in ("fo", "fo_line", "order_line", "shipment"):
                    if field != keep:
                        piece[field] += 100
            data["orders"].append(new)
            if keep != "none":
                with self.assertRaisesRegex(Fault, "cross_order_" + keep):
                    parse_bindings(encode(data).encode())
            else:
                self.assertEqual(len(parse_bindings(encode(data).encode())[1]), 2)
                new["channel"] += 1
                with self.assertRaisesRegex(Fault, "mixed_channels"):
                    parse_bindings(encode(data).encode())

    def test_empty_continuation_and_repeated_tail(self):
        for nodes, cursor in [([], None), ([1], "old"), ([1], False), ([1], "")]:
            invalid = page(nodes)
            invalid["pageInfo"]["endCursor"] = cursor
            with self.assertRaisesRegex(Fault, "bad_pagination"):
                unpack(invalid, {"old"})
        self.assertEqual(unpack(page([]), set()), ([], None))

    def test_new_fo_on_unfinished_page(self):
        def hook(src, args, payload, n):
            if n == 1:
                d = deepcopy(payload)
                order = d["data"]["order"]
                fo = order["fulfillmentOrders"]["nodes"][0]
                fo["id"] = "gid://shopify/FulfillmentOrder/999"
                order["fulfillmentOrders"] = page([fo], "more")
                return 200, d, {}
            if n == 2:
                return 503, {}, {}

        self.f.hook = hook
        self.send()
        self.assertEqual(self.run_job()["phase"], "retry")
        self.tick += 10
        self.assertIn("previous_scope_change", self.verdict()["reasons"])

    def test_partial_page_has_no_negative_evidence(self):
        def hook(src, args, payload, n):
            if n == 1:
                d = deepcopy(payload)
                order = d["data"]["order"]
                order["fulfillmentOrders"] = page(order["fulfillmentOrders"]["nodes"][:1], "more")
                return 200, d, {}
            if n == 2:
                return 503, {}, {}

        self.f.hook = hook
        self.send()
        self.assertEqual(self.run_job()["phase"], "retry")
        self.tick += 10
        self.assertTrue(self.verdict()["cancel_clear"])

    def test_second_pair_keeps_clock_before_warehouse_error(self):
        def hook(src, args, payload, n):
            if n == 3:
                d = deepcopy(payload)
                d["data"]["order"]["fulfillmentOrders"]["nodes"][0]["updatedAt"] = T2
                return 200, d, {}
            if n == 4:
                return 503, {}, {}

        self.f.hook = hook
        self.send()
        self.assertEqual(self.run_job()["phase"], "retry")
        self.tick += 10
        self.assertIn("clock_regression", self.verdict()["reasons"])

    def test_completed_sibling_survives_invalid_reply(self):
        self.f.warehouse["shipments"][1]["status"] = "Completed"
        del self.f.warehouse["shipments"][0]["products"]
        self.send()
        self.assertFalse(self.verdict()["cancel_clear"])
        self.f.shop, self.f.warehouse = snapshots()
        self.send("recheck")
        result = self.verdict()
        self.assertIn("completion_seen", result["reasons"])
        self.assertEqual(result["completed_seen"], [12])

    def test_aggregate_completed_alone(self):
        self.f.warehouse["status"] = "Completed"
        self.send()
        self.assertFalse(self.verdict()["cancel_clear"])
        self.f.warehouse["status"] = "Cancelled"
        self.send("later")
        self.assertIn("warehouse_fulfillment_seen", self.verdict()["reasons"])

    def test_no_clear_if_checkpoint_owner_dies(self):
        self.send()
        owner = self.i.claim()
        self.i.checkpoint(owner)
        self.tick += 11
        self.assertIn("interrupted_read", self.verdict()["reasons"])
        with self.assertRaisesRegex(Fault, "lease_lost"):
            self.i.checkpoint(owner)
        self.assertEqual(self.i.finish(owner, {}, {}), "lease_lost")

    def test_risk_while_superseded(self):
        def hook(src, args, payload, n):
            if n == 2:
                self.i.enqueue(501)
                d = deepcopy(payload)
                d["shipments"][0]["status"] = "Completed"
                return 200, d, {}
            if n == 3:
                return 503, {}, {}

        self.f.hook = hook
        self.send()
        self.assertEqual(self.run_job()["phase"], "superseded")
        self.assertIsNone(self.read()["result"])
        self.assertIn("completion_seen", self.verdict()["reasons"])

    def test_same_time_conflict_needs_newer_facts(self):
        self.send()
        self.assertTrue(self.verdict()["cancel_clear"])
        item = self.f.warehouse["shipments"][0]
        item["status"] = "Processing"
        self.send("conflict")
        self.assertIn("same_clock_different_facts", self.verdict()["reasons"])
        item["status"] = "Cancelled"
        self.send("prior")
        self.assertIn("same_clock_different_facts", self.verdict()["reasons"])
        item["last_update_at"] = "2026-07-02T15:13:00Z"
        self.send("fresh")
        self.assertTrue(self.verdict()["cancel_clear"])
