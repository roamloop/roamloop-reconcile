"""Save evidence before another network call can fail or a worker can change.

Incomplete pages can disprove a mapping. They can never establish completeness.
Only provider IDs, version stamps and fact digests cross the checkpoint boundary.
"""

from __future__ import annotations
from collections import Counter
import hashlib

from .contracts import (
    Fault, WH_FULFILLED_ORDERS, array, encode, instant, number, obj, shipment_status, un_gid,
)


def digest_at(at, value):
    return [at, hashlib.sha256(encode(value).encode()).hexdigest()]


class ReadFence:
    def __init__(self, link, memory, persist):
        self.link = link
        self.memory = memory
        self.persist = persist
        self.watermarks = memory.setdefault("parts", {})
        self.objections = set()
        self.fos = set()
        self.lines = {}
        self.totals = Counter()
        self.packed = {}
        self.ordered = Counter()
        for a in link.allocations:
            self.fos.add(a.fo)
            self.lines[a.fo_line] = (a.fo, a.order_line)
            self.totals[a.fo_line] += a.qty
            self.packed.setdefault(a.shipment, {})[a.product, a.inventory] = a.qty
            self.ordered[a.product] += a.qty

    def advance(self, key, at, value):
        # Conflicting evidence at one timestamp stays disputed until a newer read.
        old = self.watermarks.get(key)
        new = digest_at(at, value)
        if old and old[0] > at:
            self.objections.add("clock_regression")
        elif old and old[0] == at and old != new:
            self.objections.add("same_clock_different_facts")
            self.watermarks[key] = [at, None]
        else:
            self.watermarks[key] = new

    def shop_page(self, payload):
        # The strict parser still checks every field. Save positive observations even
        # if an unrelated sibling is malformed. Skip facts with unverified parent IDs.
        if "order" in payload:
            row = obj(payload["order"])
            if un_gid("Order", row.get("id")) != self.link.order:
                return
            if "cancelledAt" in row:
                cancelled = row["cancelledAt"]
                if cancelled is not None:
                    cancelled = instant(cancelled)
                    self.memory["cancel_seen"] = True
                self.advance("order", instant(row.get("updatedAt")), cancelled)
            nodes = array(obj(row.get("fulfillmentOrders")).get("nodes"))
        else:
            nodes = [payload.get("fulfillmentOrder")]
        for node in nodes:
            try:
                self.fulfillment(obj(node))
            except Fault:
                continue
        self.persist()

    def fulfillment(self, fo):
        if un_gid("Order", obj(fo.get("order")).get("id")) != self.link.order:
            return
        fid = un_gid("FulfillmentOrder", fo.get("id"))
        if fid not in self.fos:
            self.memory["drift"] = True
            return
        at = instant(fo.get("updatedAt"))
        holds = sorted(
            un_gid("FulfillmentHold", obj(h).get("id")) for h in array(fo.get("fulfillmentHolds"))
        )
        self.advance(f"fo:{fid}", at, [fo.get("status"), holds])
        for node in array(obj(fo.get("lineItems")).get("nodes")):
            try:
                lid = un_gid("FulfillmentOrderLineItem", obj(node).get("id"))
                if lid not in self.lines:
                    self.memory["drift"] = True
                    continue
                item = un_gid("LineItem", obj(node.get("lineItem")).get("id"))
                total = number(node.get("totalQuantity"), zero=True)
                if self.lines[lid] != (fid, item) or total != self.totals[lid]:
                    self.memory["drift"] = True
                self.advance(
                    f"line:{lid}",
                    at,
                    [fid, item, total, number(node.get("remainingQuantity"), zero=True)],
                )
            except Fault:
                continue

    def shipments(self, data):
        if (
            number(obj(data).get("id")) != self.link.warehouse_order
            or number(obj(data.get("channel")).get("id")) != self.link.channel
        ):
            return
        status = data.get("status")
        if (
            isinstance(status, str)
            and status in WH_FULFILLED_ORDERS
            and not self.memory.get("fulfilled_order_seen")
        ):
            # An order can say Fulfilled even when the optional parcel array is null.
            # Record this independently. Never infer a particular completed parcel.
            self.memory["fulfilled_order_seen"] = True
            self.persist()
        completed = set(self.memory.get("completed", []))
        for entry in array(data.get("shipments")):
            try:
                if number(obj(entry).get("order_id")) != self.link.warehouse_order:
                    continue
                sid = number(entry.get("id"))
                if sid not in self.packed:
                    self.memory["drift"] = True
                    continue
                if entry.get("status") == "Completed":
                    completed.add(sid)
                self.advance(
                    f"parcel:{sid}",
                    instant(entry.get("last_update_at")),
                    shipment_status(entry.get("status")),
                )
            except Fault:
                continue
        self.memory["completed"] = sorted(completed)
        self.persist()

    def store_complete(self, data):
        if self.fos != data["fulfillments"].keys() or self.lines.keys() != data["lines"].keys():
            self.memory["drift"] = True
        self.persist()

    def warehouse_complete(self, data):
        actual = {sid: row["items"] for sid, row in data["parcels"].items()}
        if self.packed != actual or (
            data["ordered"] is not None and data["ordered"] != dict(self.ordered)
        ):
            self.memory["drift"] = True
        self.persist()
