"""Self-contained HTTP demo. All sockets are loopback. No environment variables."""

from __future__ import annotations
import base64
from contextlib import contextmanager
import hmac
import http.client
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import tempfile
import threading
from .contracts import encode, parse_bindings, strict
from .journal import Inbox
from .webhook import FIXTURE_SIGNING, QuietServer, serve

SHOP = "fixture-green.myshopify.com"
T0 = "2026-07-02T15:10:00Z"
T1 = "2026-07-02T15:11:00Z"
T2 = "2026-07-02T15:12:00Z"


def binding():
    cols = ("fo", "fo_line", "order_line", "shipment", "product", "inventory", "qty")
    rows = [
        [301, 311, 51, 11, 401, 411, 1],
        [301, 311, 51, 12, 401, 411, 2],
        [302, 312, 52, 12, 402, 412, 1],
    ]
    return encode(
        dict(
            shop=SHOP,
            orders=[
                dict(
                    order=501,
                    channel=71,
                    warehouse_order=9001,
                    allocations=[dict(zip(cols, row, strict=True)) for row in rows],
                )
            ],
        )
    ).encode()


def event(*, order=501, at=T1, cancelled=T0):
    return encode(
        {
            "id": order,
            "admin_graphql_api_id": f"gid://shopify/Order/{order}",
            "updated_at": at,
            "cancelled_at": cancelled,
        }
    ).encode()


def headers(raw, delivery="delivery-A", *, secret=FIXTURE_SIGNING, topic="orders/cancelled"):
    return {
        "Content-Type": "application/json",
        "X-Shopify-Topic": topic,
        "X-Shopify-Hmac-Sha256": base64.b64encode(hmac.digest(secret, raw, "sha256")).decode(
            "ascii"
        ),
        "X-Shopify-Webhook-Id": delivery,
        "X-Shopify-Event-Id": "shared-event",
        "X-Shopify-Shop-Domain": SHOP,
        "X-Shopify-API-Version": "2026-07",
    }


def page(nodes, after=None):
    return {"nodes": nodes, "pageInfo": {"hasNextPage": after is not None, "endCursor": after}}


def line(lid, order_line, qty):
    return {
        "id": f"gid://shopify/FulfillmentOrderLineItem/{lid}",
        "totalQuantity": qty,
        "remainingQuantity": 0,
        "lineItem": {"id": f"gid://shopify/LineItem/{order_line}"},
    }


def fulfillment(fid, row):
    return {
        "id": f"gid://shopify/FulfillmentOrder/{fid}",
        "status": "CANCELLED",
        "updatedAt": T1,
        "order": {"id": "gid://shopify/Order/501"},
        "fulfillmentHolds": [],
        "lineItems": page([row]),
    }


def parcel(sid, items, status="Cancelled"):
    return {
        "id": sid,
        "order_id": 9001,
        "last_update_at": T2,
        "status": status,
        "products": [{"id": p, "inventory_items": [{"id": i, "quantity": q}]} for p, i, q in items],
    }


def snapshots(case="clear"):
    fos = [fulfillment(301, line(311, 51, 3)), fulfillment(302, line(312, 52, 1))]
    shop = dict(
        data=dict(
            order=dict(
                id="gid://shopify/Order/501",
                updatedAt=T1,
                cancelledAt=T0,
                fulfillmentOrders=page(fos),
            )
        )
    )
    parcels = [parcel(11, [(401, 411, 1)]), parcel(12, [(401, 411, 2), (402, 412, 1)])]
    wms = {"id": 9001, "channel": {"id": 71}, "status": "Cancelled", "shipments": parcels}
    if case == "split":
        wms["status"] = "Partially Fulfilled"
        parcels[1]["status"] = "Completed"
    elif case == "swap":
        parcels[1]["products"] = parcel(12, [(401, 411, 1), (402, 412, 2)])["products"]
    elif case == "hold":
        fos[1]["fulfillmentHolds"] = [dict(id="gid://shopify/FulfillmentHold/909")]
        fos[1]["status"] = "ON_HOLD"
    elif case == "replace":
        parcels[1]["id"] = 13
    elif case == "hidden":
        fos.pop()
    elif case == "late":
        parcels[1]["last_update_at"] = T0
    elif case == "open":
        shop["data"]["order"]["cancelledAt"] = None
        for fo in fos:
            fo["status"] = "OPEN"
        for p in parcels:
            p["status"] = "Processing"
        wms["status"] = "Processing"
    elif case != "clear":
        raise ValueError("unknown demo case")
    return shop, wms


def request(port, method, path, raw=None, hdrs=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        conn.request(method, path, raw, hdrs or {})
        r = conn.getresponse()
        return r.status, strict(r.read())
    finally:
        conn.close()


@contextmanager
def running(server):
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    with server:
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=3)


class Fixture:
    """Optional reply hook drives provider races, pagination and transport errors in tests."""

    def __init__(self, case="clear", hook=None):
        self.shop, self.warehouse = snapshots(case)
        self.calls = []
        self.hook = hook

    def reply(self, method, path, hdr, raw):
        if method == "POST" and path == "/admin/api/2026-07/graphql.json":
            source = "shop"
            data = strict(raw)
            q = data["query"]
            if not (
                hdr["Host"] == SHOP
                and hdr["X-Shopify-Access-Token"] == "fixture-shop"
                and "Authorization" not in hdr
                and hdr["Content-Type"] == "application/json"
                and "mutation" not in q
                and q.startswith("query ")
                and "fulfillmentHolds" in q
            ):
                return 400, {}, {}
            variables = data["variables"]
            if not self.hook and variables != {
                "id": "gid://shopify/Order/501",
                "after": None,
                "lineAfter": None,
            }:
                return 400, {}, {}
            payload = self.shop
        elif method == "GET" and path == "/2026-07/order/9001":
            source = "warehouse"
            if not (
                hdr["Host"] == "api.shipbob.com"
                and hdr["shipbob_channel_id"] == "71"
                and hdr["Authorization"] == "Bearer fixture-wms"
                and "X-Shopify-Access-Token" not in hdr
                and not raw
            ):
                return 400, {}, {}
            variables = {}
            payload = self.warehouse
        else:
            return 404, {}, {}
        self.calls.append((source, variables))
        if self.hook:
            custom = self.hook(source, variables, payload, len(self.calls))
            if custom is not None:
                return custom
        return 200, payload, {"X-Shopify-API-Version": "2026-07"} if source == "shop" else {}

    def server(self):
        owner = self

        class Local(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_query(self):
                size = int(self.headers.get("Content-Length", "0"))
                status, data, headers = owner.reply(
                    self.command, self.path, self.headers, self.rfile.read(size)
                )
                out = data if isinstance(data, bytes) else encode(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(out)))
                if "Content-Type" not in headers:
                    self.send_header("Content-Type", "application/json")
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(out)

            do_POST = handle_query
            do_GET = handle_query

        return QuietServer(("127.0.0.1", 0), Local)


def demo(case="split"):
    upstream = Fixture(case)
    raw = event()
    h = headers(raw)
    with tempfile.TemporaryDirectory() as td, running(upstream.server()) as port:

        def receiver():
            inbox = Inbox(Path(td) / "orders.db", *parse_bindings(binding()), fixture=True)
            return serve(inbox, FIXTURE_SIGNING, mock_port=port)

        with running(receiver()) as addr:
            a, b = (request(addr, "POST", "/hooks/shopify", raw, h) for _ in range(2))
            if (
                a != (200, {"receipt": "queued"})
                or b != (200, {"receipt": "duplicate"})
                or upstream.calls
            ):
                raise RuntimeError("receipt or isolation check failed")
        with running(receiver()) as addr:
            job = request(addr, "POST", "/_test/run")[1]
            evidence = request(addr, "GET", "/_test/orders/501")[1]
        return dict(
            receipts=[a[1]["receipt"], b[1]["receipt"]],
            resumed=True,
            reads=[k for k, _ in upstream.calls],
            job=job,
            observation=evidence,
        )
