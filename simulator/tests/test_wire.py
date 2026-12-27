"""Protocol samples use test identifiers and no network calls."""

import json
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from roamloop_reconcile.api import Session
from roamloop_reconcile.contract import fixture
from roamloop_reconcile.replay import replay, example
from roamloop_reconcile.wire import PROFILE, hook_event, order_request, sample, gid


class Wire(unittest.TestCase):
    def test_read_only_order(self):
        with Session() as s:
            original = s.reset()
            req = order_request(fixture("order"))
            answer = s.order_call(req)["result"]
            self.assertEqual(json.loads(answer["content"][0]["text"]), answer["structuredContent"])
            self.assertEqual(answer["structuredContent"]["id"], req["params"]["arguments"]["id"])
            for name in ("list_orders", "cancel_order", "refundCreate"):
                with self.assertRaises(ValueError):
                    s.order_call({**req, "params": {**req["params"], "name": name}})
            req["params"]["arguments"]["id"] = gid("Order", 702)
            with self.assertRaises(ValueError):
                s.order_call(req)
            self.assertEqual(s.state(), original)
            s.reset("calendar")
            with self.assertRaises(ValueError):
                s.order_call(order_request(fixture("order")))

    def test_refund_absent_until_confirmed(self):
        with Session() as s:
            s.reset()
            req = order_request(fixture("order"))

            def read():
                return s.order_call(req)["result"]["structuredContent"]["adjustments"]

            s.step({"type": "intent", "op": "refund", "version": 1, "id": "r1", "refund_to": 450})
            s.step({"type": "tick"})
            self.assertEqual(read(), [])
            s.step({"type": "external", "op": "rotate"})
            s.step({"type": "tick"})
            self.assertEqual(read()[0]["totals"][0]["amount"], -450)
            self.assertEqual(read()[0]["occurred_at"], "2026-01-01T00:00:02+00:00")
            s.step({"type": "availability", "service": "merchant", "up": False})
            with self.assertRaises(ValueError):
                read()

    def test_normalization_keeps_only_ids(self):
        body = {"id": gid("Order", 701), "label": "discard"}
        headers = {
            "X-Shopify-Topic": "orders/updated",
            "X-Shopify-Webhook-Id": "D",
            "X-Shopify-Event-Id": "E",
        }
        event = hook_event(headers, body, order_id=701)
        self.assertEqual(
            event,
            {
                "type": "webhook",
                "id": "D",
                "event_id": "E",
                "source": "shopify",
                "topic": "orders/updated",
            },
        )
        with self.assertRaises(ValueError):
            hook_event(headers, body, order_id=702)
        with self.assertRaises(ValueError):
            hook_event(headers | {"x-shopify-topic": "orders/create"}, body, order_id=701)
        with Session() as s:
            s.reset()
            s.step(event)
            again = s.step(
                hook_event(headers | {"X-Shopify-Webhook-Id": "D2"}, body, order_id=701)
            )
            self.assertEqual(again["metrics"]["observed_duplicates"], 1)
            self.assertIsNone(again["goal"])

    def test_wire_separates_ack_from_funds(self):
        frames = sample(replay(example("order")))["frames"]
        effects = [w for r in frames for w in r["writes"]]
        self.assertEqual(
            [w["operation"] for w in effects],
            [
                "fulfillmentOrderSubmitCancellationRequest",
                "orderCancel",
                "refundCreate",
                "notification.send",
            ],
        )
        self.assertFalse(effects[1]["variables"]["refundMethod"]["originalPaymentMethodsRefund"])
        self.assertEqual(
            effects[0]["response"]["fulfillmentOrder"]["requestStatus"], "CANCELLATION_REQUESTED"
        )
        tx = effects[2]["variables"]["input"]["transactions"][0]
        self.assertEqual(tx["amount"], "25.00")
        paid = frames[-1]["provider_reads"]["transactions"][0]
        self.assertEqual(paid["parentTransaction"]["id"], tx["parentId"])
        self.assertNotIn("instrument_revision", json.dumps(frames))
        states = [t["status"] for r in frames for t in r["provider_reads"]["transactions"]]
        self.assertIn("PENDING", states)
        self.assertEqual(states[-1], "SUCCESS")

    def test_wire_minor_units(self):
        for curr, amount in (("JPY", "1050"), ("USD", "10.50"), ("KWD", "1.050")):
            with self.subTest(curr=curr):
                data = {
                    "fixture": {"kind": "order", "currency": curr},
                    "actions": [
                        {
                            "type": "intent",
                            "op": "refund",
                            "id": "r",
                            "version": 1,
                            "refund_to": 1050,
                        },
                        {"type": "tick"},
                    ],
                }
                write = sample(replay(data))["frames"][-1]["writes"][0]
                self.assertEqual(write["variables"]["input"]["transactions"][0]["amount"], amount)


@unittest.skipUnless(find_spec("mcp"), "Install the optional MCP SDK")
class OrderStdio(unittest.IsolatedAsyncioTestCase):
    async def test_order_client_sees_only_its_checkout(self):
        from mcp import Client, StdioServerParameters, MCPError

        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.sqlite"
            with Session(db) as s:
                original = s.reset()
                params = StdioServerParameters(
                    command=sys.executable,
                    args=[
                        "-B",
                        "-m",
                        "roamloop_reconcile.mcp_server",
                        "--orders-only",
                        "--db",
                        str(db),
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                )
                async with Client(params, read_timeout_seconds=20) as client:
                    tools = (await client.list_tools()).tools
                    self.assertEqual([t.name for t in tools], ["get_order"])
                    self.assertTrue(tools[0].annotations.read_only_hint)
                    args = {"id": gid("Order", 701), "meta": {"ucp-agent": {"profile": PROFILE}}}
                    result = await client.call_tool("get_order", args)
                    self.assertFalse(result.is_error, result.content)
                    self.assertEqual(result.structured_content["label"], "#701")
                    self.assertEqual(s.state(), original)
                    for bad in (
                        args | {"id": gid("Order", 702)},
                        {"id": gid("Order", 701)},
                        args | {"meta": {"ucp-agent": {"profile": "https://other.invalid"}}},
                    ):
                        self.assertTrue((await client.call_tool("get_order", bad)).is_error)
                    for name in ("reset", "step", "orderCancel", "list_orders"):
                        with self.assertRaises(MCPError):
                            await client.call_tool(name, {})
                    self.assertEqual(s.state(), original)
                    s.step({"type": "external", "op": "merchant_cancel"})
                    after = (await client.call_tool("get_order", args)).structured_content
                    self.assertEqual(after["adjustments"][0]["type"], "cancellation")
