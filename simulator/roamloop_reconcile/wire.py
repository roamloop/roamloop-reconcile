"""Representative public order shapes. Pure projections, no HTTP or provider credentials.

The buyer channel only describes committed changes reported to the storefront. The
merchant job, independently controlled warehouse and original payment have separate reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

from .contract import choice, code, dumps, fields, fixture, integer, require

UCP = "2026-08-25"
PROFILE = "https://agent.invalid/ucp/profile"
REQUEST = {
    "none": "ACCEPTED",
    "pending": "CANCELLATION_REQUESTED",
    "accepted": "CANCELLATION_ACCEPTED",
    "rejected": "CANCELLATION_REJECTED",
}
TRANSACTION = {"success": "SUCCESS", "pending": "PENDING", "failed": "FAILURE"}
DECIMALS = {
    "USD": 2,
    "EUR": 2,
    "CNY": 2,
    "GBP": 2,
    "CAD": 2,
    "AUD": 2,
    "HKD": 2,
    "SGD": 2,
    "JPY": 0,
    "KRW": 0,
    "KWD": 3,
    "BHD": 3,
}


def gid(kind, number):
    return f"gid://shopify/{kind}/{number}"


def order_request(f):
    require(f["kind"] == "order", "order fixture required")
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "get_order",
            "arguments": {
                "meta": {"ucp-agent": {"profile": PROFILE}},
                "id": gid("Order", f["order_id"]),
            },
        },
    }


def stamp(t):
    epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return (epoch + timedelta(seconds=t)).isoformat()


def _total(amount):
    return [{"type": "total", "amount": amount}]


def order_payload(f, services):
    """The warehouse state is intentionally absent. Payment adjustments are success-only."""
    m, p = services["merchant"], services["payment"]
    number = f["order_id"]
    line = gid("LineItem", number)
    cancelled = m["status"] == "cancelled"
    adjustments = []
    if cancelled:
        adjustments.append(
            {
                "id": gid("SalesAgreement", number),
                "type": "cancellation",
                "occurred_at": stamp(m.get("completed_at", 0)),
                "status": "completed",
                "totals": _total(-f["captured"]),
                "line_items": [{"id": line, "quantity": -1}],
            }
        )
    for i, entry in enumerate(p["entries"], start=1):
        if (
            entry["status"] == "success"
            and entry["parent"] == f["parent"]
            and entry["currency"] == f["currency"]
        ):
            adjustments.append(
                {
                    "id": gid("OrderTransaction", number * 10000 + i),
                    "type": "refund_transaction",
                    "status": "completed",
                    "occurred_at": stamp(entry.get("completed_at", 0)),
                    "totals": _total(-entry["amount"]),
                    "line_items": [],
                }
            )
    current = 0 if cancelled else f["captured"]
    return {
        "ucp": {"version": UCP, "capabilities": {"dev.ucp.shopping.order": [{"version": UCP}]}},
        "id": gid("Order", number),
        "label": f"#{number}",
        "currency": f["currency"],
        "checkout_id": gid("Checkout", number),
        "permalink_url": f"https://shop.invalid/orders/{number}",
        "totals": _total(current),
        "line_items": [
            {
                "id": line,
                "item": {
                    "id": gid("ProductVariant", 1),
                    "title": "Parcel",
                    "price": f["captured"],
                },
                "quantity": {"original": 1, "total": int(not cancelled), "fulfilled": 0},
                "totals": _total(current),
                "status": "cancelled" if cancelled else "pending",
                "parent_id": None,
            }
        ],
        "fulfillment": {"expectations": [], "events": []},
        "adjustments": adjustments,
    }


def call_order(f, world, request):
    """Read-only tools/call for the fixture's originating channel. The profile URI is inert."""
    fields(request, ("id", "jsonrpc", "method", "params"))
    require(
        request["jsonrpc"] == "2.0" and request["method"] == "tools/call", "expected tools/call"
    )
    require(f["kind"] == "order", "order fixture required")
    params = request["params"]
    fields(params, ("name", "arguments"))
    require(params["name"] == "get_order", "only get_order is supported")
    args = params["arguments"]
    require(
        args == order_request(f)["params"]["arguments"], "outside the synthetic checkout scope"
    )
    require(
        not world["offline"].get("merchant") and not world["lag"].get("merchant"),
        "order snapshot unavailable",
    )
    value = order_payload(f, world["services"])
    return {
        "jsonrpc": "2.0",
        "id": request["id"],
        "result": {
            "isError": False,
            "structuredContent": value,
            "content": [{"type": "text", "text": dumps(value)}],
        },
    }


def hook_event(headers, payload, *, order_id):
    """Normalize only identifiers, never persist a raw buyer payload. Pre-authenticated fixtures only."""
    require(
        isinstance(headers, dict) and isinstance(payload, dict),
        "expected synthetic order envelope",
    )
    require(all(isinstance(k, str) for k in headers), "invalid headers")
    h = {k.lower(): v for k, v in headers.items()}
    require(len(h) == len(headers), "conflicting headers")
    require(payload.get("id") == gid("Order", integer(order_id, 1, 2**53 - 1)), "wrong order")
    topic = choice(h.get("x-shopify-topic"), ("orders/updated", "orders/create", "orders/delete"))
    return {
        "type": "webhook",
        "source": "shopify",
        "topic": topic,
        "id": code(h.get("x-shopify-webhook-id")),
        "event_id": code(h.get("x-shopify-event-id")),
    }


def _value(units, currency):
    require(currency in DECIMALS, "wire example has no exponent for this currency")
    places = DECIMALS[currency]
    if not places:
        return str(units)
    major, minor = divmod(units, 10**places)
    return f"{major}.{minor:0{places}d}"


@dataclass(frozen=True)
class MerchantProjection:
    """Map synthetic payment references to numeric GraphQL IDs without using any instrument token."""

    order_id: int
    parent: str

    def transaction(self):
        return gid("OrderTransaction", self.order_id * 10000)

    def writes(self, effect):
        oid = gid("Order", self.order_id)
        name, b = effect["effect"], effect["body"]
        if name == "wms.cancel_requested":
            return {
                "operation": "fulfillmentOrderSubmitCancellationRequest",
                "variables": {"id": gid("FulfillmentOrder", self.order_id)},
                "response": {
                    "fulfillmentOrder": {"requestStatus": REQUEST["pending"]},
                    "userErrors": [],
                },
            }
        if name == "merchant.cancel_requested":
            return {
                "operation": "orderCancel",
                "variables": {
                    "orderId": oid,
                    "restock": False,
                    "notifyCustomer": False,
                    "refundMethod": {"originalPaymentMethodsRefund": False},
                    "reason": "CUSTOMER",
                },
                "response": {"job": {"done": False}, "userErrors": []},
            }
        if name == "payment.submitted":
            require(
                b["parent"] == self.parent, "refund does not belong to the captured transaction"
            )
            tx = {
                "kind": "REFUND",
                "parentId": self.transaction(),
                "orderId": oid,
                "gateway": "test",
                "amount": _value(b["amount"], b["currency"]),
            }
            key = str(uuid5(NAMESPACE_URL, oid + "/" + effect["key"]))
            return {
                "operation": "refundCreate",
                "directives": {"idempotent": {"key": key}},
                "variables": {
                    "input": {
                        "orderId": oid,
                        "notify": False,
                        "currency": b["currency"],
                        "transactions": [tx],
                    }
                },
            }
        return {"operation": name, "fixture": b, "idempotency_key": effect["key"]}

    def reads(self, services):
        w = services["wms"]
        return {
            "fulfillmentOrder": {
                "id": gid("FulfillmentOrder", self.order_id),
                "requestStatus": REQUEST[w["request"]],
            },
            "wms": {"shipment_id": w["shipment_id"], "phase": w["phase"], "revision": w["rev"]},
            "transactions": [
                {
                    "id": gid("OrderTransaction", self.order_id * 10000 + i),
                    "kind": "REFUND",
                    "status": TRANSACTION[row["status"]],
                    "parentTransaction": {"id": self.transaction()}
                    if row["parent"] == self.parent
                    else None,
                    "amountSet": {
                        "shopMoney": {
                            "amount": _value(row["amount"], row["currency"]),
                            "currencyCode": row["currency"],
                        }
                    },
                }
                for i, row in enumerate(services["payment"]["entries"], 1)
            ],
        }


def sample(trace):
    """Generate an offline transcript. Truth snapshots are supplied only by the replay observer."""
    f = fixture(trace["fixture"])
    request = order_request(f)
    scope = MerchantProjection(f["order_id"], f["parent"])
    out = []
    for frame in trace["frames"]:
        if frame["index"] and not frame["effects"] and frame["action"]["type"] != "checkpoint":
            continue
        services = frame["truth"]
        out.append(
            {
                "frame": frame["index"],
                "clock": frame["snapshot"]["clock"],
                "buyer_snapshot": order_payload(f, services),
                "provider_reads": scope.reads(services),
                "writes": [scope.writes(e) for e in frame["effects"] if e["actor"] == "worker"],
            }
        )
    return {
        "example": "synthetic projections after each effect",
        "order_mcp_request": request,
        "frames": out,
    }
