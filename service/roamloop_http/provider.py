"""Two read-only provider requests. Local fixtures bind only to numeric loopback."""

from __future__ import annotations
from dataclasses import dataclass, field
import http.client
import math
import ssl
from .contracts import (
    SHOPIFY_VERSION,
    SHIPBOB_VERSION,
    Fault,
    Link,
    array,
    encode,
    gid,
    un_gid,
    instant,
    need,
    number,
    obj,
    strict,
    shop_label,
    STORE_STATES,
    WH_STATES,
    WH_FULFILLED_ORDERS,
    shipment_status,
)

# No mutation and no interpolation. Fetch minimal identifiers, state, clocks and unit counts.
FO = """id status updatedAt order { id } fulfillmentHolds { id }
      lineItems(first: 25, after: $lineAfter) {
        nodes { id lineItem { id } totalQuantity remainingQuantity }
        pageInfo { hasNextPage endCursor }
      }"""
ORDER_QUERY = (
    """query StoreOrder($id: ID!, $after: String, $lineAfter: String) {
  order(id: $id) {
    id updatedAt cancelledAt
    fulfillmentOrders(first: 12, after: $after, displayable: false) {
      pageInfo { hasNextPage endCursor }
      nodes { """
    + FO
    + """ }
    }
  }
}"""
)
LINES_QUERY = (
    """query MoreLines($id: ID!, $lineAfter: String!) {
  fulfillmentOrder(id: $id) { """
    + FO
    + """ }
}"""
)


@dataclass(frozen=True)
class Reader:
    shop: str
    channel: int
    shop_token: str = field(repr=False)
    wms_token: str = field(repr=False)
    local_port: int | None = None
    timeout: float = 4.0

    def __post_init__(self):
        shop_label(self.shop)
        number(self.channel)
        need(
            isinstance(self.timeout, (int, float))
            and math.isfinite(self.timeout)
            and 0 < self.timeout <= 20,
            "bad_timeout",
        )
        for value in (self.shop_token, self.wms_token):
            need(
                isinstance(value, str)
                and 0 < len(value) <= 8192
                and all(32 < ord(c) < 127 for c in value),
                "invalid_credential",
            )
        if self.local_port is not None:
            need(
                number(self.local_port) < 65536
                and self.shop_token == "fixture-shop"
                and self.wms_token == "fixture-wms",
                "fixture_only",
            )

    def request(self, target, method, path, headers, payload=None):
        # The call sites choose one host and one method. No redirect, implicit proxy or fallback.
        if self.local_port is not None:
            conn = http.client.HTTPConnection("127.0.0.1", self.local_port, timeout=self.timeout)
        else:
            conn = http.client.HTTPSConnection(
                target, timeout=self.timeout, context=ssl.create_default_context()
            )
        try:
            data = None if payload is None else encode(payload).encode()
            conn.request(
                method,
                path,
                body=data,
                headers={
                    "Host": target,
                    "Accept": "application/json",
                    "User-Agent": "RoamLoop-Readback/0.2",
                    **headers,
                },
            )
            r = conn.getresponse()
            if r.status == 429 or 500 <= r.status < 600 or r.status == 408:
                delay = r.getheader("Retry-After", "")
                raise Fault(
                    "provider_busy",
                    True,
                    max(1, min(3600, int(delay)))
                    if delay.isascii() and delay.isdigit() and len(delay) < 10
                    else 5,
                )
            if 300 <= r.status < 400:
                raise Fault("redirect_refused")
            if r.status in (401, 403):
                raise Fault("read_access")
            need(r.status == 200, "provider_http")
            need(r.headers.get_content_type() == "application/json", "reply_type")
            if target == self.shop:
                need(
                    r.getheader("X-Shopify-API-Version", SHOPIFY_VERSION) == SHOPIFY_VERSION,
                    "api_version_changed",
                )
            cap = 4 * 1024 * 1024
            raw = r.read(cap + 1)
            need(len(raw) <= cap, "oversize_reply")
            return strict(raw)
        except (OSError, http.client.HTTPException, TimeoutError):
            raise Fault("network_read", True) from None
        finally:
            conn.close()

    def graph(self, query, variables):
        need(query in (ORDER_QUERY, LINES_QUERY), "unknown_query")
        body = self.request(
            self.shop,
            "POST",
            f"/admin/api/{SHOPIFY_VERSION}/graphql.json",
            {"X-Shopify-Access-Token": self.shop_token, "Content-Type": "application/json"},
            dict(query=query, variables=variables),
        )
        if "errors" in body and body["errors"] != []:
            for e in array(body.get("errors")):
                code = obj(obj(e).get("extensions", {})).get("code")
                if code == "THROTTLED":
                    raise Fault("graphql_busy", True, 5)
            raise Fault("graphql_errors")
        return obj(body.get("data"))

    def check(self, link):
        need(
            isinstance(link, Link) and link.shop == self.shop and link.channel == self.channel,
            "wrong_binding",
        )

    def store(self, link, *, fence=None):
        self.check(link)
        return read_store(self.graph, link.order, fence=fence)

    def warehouse(self, link, *, fence=None):
        self.check(link)
        data = self.request(
            "api.shipbob.com",
            "GET",
            f"/{SHIPBOB_VERSION}/order/{link.warehouse_order}",
            {"Authorization": f"Bearer {self.wms_token}", "shipbob_channel_id": str(self.channel)},
        )
        if fence is not None:
            fence.shipments(data)
        return read_warehouse(data, link)


def unpack(page, seen):
    nodes = array(obj(page).get("nodes"))
    info = obj(page.get("pageInfo"))
    need(type(info.get("hasNextPage")) is bool, "pagination_unknown")
    need(nodes or not seen, "bad_pagination")
    cursor = info.get("endCursor")
    if not info["hasNextPage"]:
        if cursor is not None:
            need(
                nodes
                and isinstance(cursor, str)
                and 0 < len(cursor) <= 2048
                and cursor not in seen,
                "bad_pagination",
            )
        return nodes, None
    need(
        nodes and isinstance(cursor, str) and 0 < len(cursor) <= 2048 and cursor not in seen,
        "bad_pagination",
    )
    seen.add(cursor)
    return nodes, cursor


def _fo_head(fo, order_id):
    need(un_gid("Order", obj(obj(fo).get("order")).get("id")) == order_id, "foreign_fulfillment")
    state = fo.get("status")
    need(isinstance(state, str) and state in STORE_STATES, "unknown_fulfillment_state")
    holds = sorted(
        un_gid("FulfillmentHold", obj(x).get("id")) for x in array(fo.get("fulfillmentHolds"))
    )
    need(len(holds) == len(set(holds)), "duplicate_hold")
    return (un_gid("FulfillmentOrder", fo.get("id")), state, instant(fo.get("updatedAt")), holds)


def read_store(graph, order_id, *, fence=None):
    seen = set()
    cursor = None
    head = None
    fos = {}
    lines = {}
    pages = 0

    def ask(q, args):
        nonlocal pages
        pages += 1
        need(pages <= 32, "page_limit")
        result = graph(q, args)
        if fence is not None:
            fence.shop_page(result)
        return result

    while True:
        record = obj(
            ask(ORDER_QUERY, dict(id=gid("Order", order_id), after=cursor, lineAfter=None)).get(
                "order"
            )
        )
        need(un_gid("Order", record.get("id")) == order_id, "store_order_mismatch")
        need("cancelledAt" in record, "cancel_status_missing")
        stamp = (
            instant(record.get("updatedAt")),
            None if record["cancelledAt"] is None else instant(record["cancelledAt"]),
        )
        if head and stamp != head:
            raise Fault("shop_changed_during_read", True)
        head = stamp
        nodes, cursor = unpack(record.get("fulfillmentOrders"), seen)
        for fo in nodes:
            fid, state, at, holds = _fo_head(fo, order_id)
            need(fid not in fos, "duplicate_fulfillment")
            fos[fid] = {"status": state, "at": at, "holds": holds}
            sub_seen = set()
            while True:
                lns, more = unpack(fo.get("lineItems"), sub_seen)
                for ln in lns:
                    lid = un_gid("FulfillmentOrderLineItem", obj(ln).get("id"))
                    item = un_gid("LineItem", obj(ln.get("lineItem")).get("id"))
                    total = number(ln.get("totalQuantity"), zero=True)
                    remaining = number(ln.get("remainingQuantity"), zero=True)
                    need(remaining <= total, "invalid_remaining")
                    need(lid not in lines, "duplicate_fo_line")
                    lines[lid] = {
                        "fo": fid,
                        "order_line": item,
                        "total": total,
                        "remaining": remaining,
                    }
                if more is None:
                    break
                fo = obj(
                    ask(LINES_QUERY, dict(id=gid("FulfillmentOrder", fid), lineAfter=more)).get(
                        "fulfillmentOrder"
                    )
                )
                if _fo_head(fo, order_id) != (fid, state, at, holds):
                    raise Fault("line_page_drift", True)
        if cursor is None:
            break
    return {"at": head[0], "cancelled": head[1], "fulfillments": fos, "lines": lines}


def read_warehouse(data, link):
    need(number(obj(data).get("id")) == link.warehouse_order, "wms_order_mismatch")
    need(number(obj(data.get("channel")).get("id")) == link.channel, "wrong_channel")
    status = data.get("status")
    need(
        isinstance(status, str) and status in (WH_STATES | WH_FULFILLED_ORDERS),
        "unknown_order_state",
    )
    parcels = {}
    for entry in array(data.get("shipments")):
        sid = number(obj(entry).get("id"))
        need(sid not in parcels, "duplicate_shipment")
        need(number(entry.get("order_id")) == link.warehouse_order, "foreign_shipment")
        state = shipment_status(entry.get("status"))
        need(isinstance(state, str) and state in WH_STATES, "unknown_shipment_state")
        time = instant(entry.get("last_update_at"))
        items = {}
        products = set()
        for p in array(entry.get("products")):
            item = number(obj(p).get("id"))
            need(item not in products, "ambiguous_product_rows")
            products.add(item)
            inventory = array(p.get("inventory_items"))
            need(inventory, "missing_inventory")
            for stock in inventory:
                key = (item, number(obj(stock).get("id")))
                need(key not in items, "ambiguous_inventory_row")
                items[key] = number(stock.get("quantity"), zero=True)
        parcels[sid] = {"at": time, "status": state, "items": items}
    ordered = None
    if "products" in data:
        ordered = {}
        for p in array(data["products"]):
            k = number(obj(p).get("id"))
            need(k not in ordered, "ambiguous_order_product")
            ordered[k] = number(p.get("quantity"), zero=True)
    return {"status": status, "parcels": parcels, "ordered": ordered}
