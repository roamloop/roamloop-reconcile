"""Narrow data contract. All state and request paths bind to local IDs."""

from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
import json
import re

SHOPIFY_VERSION = "2026-07"
SHIPBOB_VERSION = "2026-07"
MAX_ID = 2**63 - 1
TOPICS = frozenset(["orders/updated", "orders/cancelled"])
SHOP_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com")
WH_STATES = frozenset(["Processing", "Cancelled", "Completed", "On Hold", "Exception"])
WH_FULFILLED_ORDERS = frozenset(["Completed", "Partially Fulfilled", "PartiallyFulfilled", "Fulfilled"])
STORE_STATES = frozenset(
    ["OPEN", "ON_HOLD", "CANCELLED", "IN_PROGRESS", "INCOMPLETE", "CLOSED", "SCHEDULED"]
)


def shipment_status(value):
    # The order endpoint uses OnHold. The status guide uses On Hold.
    return "On Hold" if value == "OnHold" else value


class Fault(Exception):
    """Only fixed machine codes are suitable for local storage."""

    def __init__(self, code, retry=False, delay=0):
        if not re.fullmatch(r"[a-z0-9_]{1,65}", code):
            code = "unclassified"
        super().__init__(code)
        self.code = code
        self.retry = retry
        self.delay = delay


def need(expr, code="invalid_shape"):
    if not expr:
        raise Fault(code)


def obj(x):
    need(isinstance(x, dict))
    return x


def array(x):
    need(isinstance(x, list))
    return x


def number(x, *, zero=False):
    need(type(x) is int and (0 if zero else 1) <= x <= MAX_ID, "invalid_integer")
    return x


def shop_label(s):
    need(isinstance(s, str) and SHOP_RE.fullmatch(s), "bad_shop")
    return s


def instant(x):
    # Do not let datetime silently discard a newer sub-microsecond version.
    need(isinstance(x, str) and len(x) <= 40, "timestamp_shape")
    match = re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.([0-9]{1,9}))?(?:Z|[+-][0-2][0-9]:[0-5][0-9])",
        x,
    )
    need(match, "timestamp_shape")
    nanos = (match[1] or "").ljust(9, "0")
    try:
        d = datetime.fromisoformat(x)
        if d.tzinfo is None:
            raise ValueError
        return (
            d.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
            + "."
            + nanos
            + "Z"
        )
    except (ValueError, OverflowError):
        raise Fault("timestamp_shape") from None


def encode(d):
    return json.dumps(d, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",", ":"))


def strict(raw):
    def fields(pairs):
        obj = dict(pairs)
        need(len(obj) == len(pairs), "duplicate_keys")
        return obj

    def bad(s):
        raise Fault("non_finite_json")

    try:
        return obj(json.loads(raw.decode("utf8"), object_pairs_hook=fields, parse_constant=bad))
    except (ValueError, RecursionError, UnicodeError, OverflowError):
        raise Fault("invalid_json") from None


def gid(kind, n):
    return f"gid://shopify/{kind}/{number(n)}"


def un_gid(kind, value):
    prefix = f"gid://shopify/{kind}/"
    need(isinstance(value, str) and value.startswith(prefix), "bad_shopify_id")
    tail = value[len(prefix) :]
    need(re.fullmatch("[1-9][0-9]{0,18}", tail), "bad_shopify_id")
    return number(int(tail))


@dataclass(frozen=True, order=True)
class Allocation:
    """An explicit independently supplied unit mapping, never inferred from SKU or list position."""

    fo: int
    fo_line: int
    order_line: int
    shipment: int
    product: int
    inventory: int
    qty: int


@dataclass(frozen=True)
class Link:
    shop: str
    order: int
    channel: int
    warehouse_order: int
    allocations: tuple[Allocation, ...]

    def __post_init__(self):
        shop_label(self.shop)
        for n in [self.order, self.channel, self.warehouse_order]:
            number(n)
        need(
            isinstance(self.allocations, tuple) and 0 < len(self.allocations) <= 5000,
            "allocation_count",
        )
        seen = set()
        fo_claim = {}
        inv_claim = {}
        for a in self.allocations:
            need(isinstance(a, Allocation))
            for n in asdict(a).values():
                number(n)
            key = (a.fo_line, a.shipment, a.product, a.inventory)
            need(key not in seen, "duplicate_allocation")
            seen.add(key)
            line = (a.fo, a.order_line)
            need(fo_claim.setdefault(a.fo_line, line) == line, "ambiguous_store_line")
            # One-to-one unit crosswalk. Bundles and repeated product identities need richer facts.
            item = (a.shipment, a.product, a.inventory)
            need(inv_claim.setdefault(item, a.fo_line) == a.fo_line, "ambiguous_inventory")

    @property
    def signature(self):
        rows = asdict(self)
        rows["allocations"] = [asdict(a) for a in sorted(self.allocations)]
        return hashlib.sha256(encode(rows).encode()).hexdigest()


def parse_bindings(data):
    src = strict(data)
    need(set(src) == {"shop", "orders"}, "config_keys")
    shop = shop_label(src["shop"])
    links = {}
    used = set()
    shipments = set()
    channel = None
    owners = {field: {} for field in ("fo", "fo_line", "order_line")}
    for x in array(src["orders"]):
        need(set(obj(x)) == {"order", "warehouse_order", "channel", "allocations"}, "mapping_keys")
        rows = []
        for a in array(x["allocations"]):
            need(set(obj(a)) == set(Allocation.__annotations__), "allocation_keys")
            rows.append(Allocation(**a))
        link = Link(shop, x["order"], x["channel"], x["warehouse_order"], tuple(rows))
        if channel is None:
            channel = link.channel
        need(link.channel == channel, "mixed_channels")
        for a in link.allocations:
            for field, ids in owners.items():
                need(
                    ids.setdefault(getattr(a, field), link.order) == link.order,
                    "cross_order_" + field,
                )
        key = (link.channel, link.warehouse_order)
        packed = {(link.channel, z.shipment) for z in link.allocations}
        need(
            link.order not in links and key not in used and shipments.isdisjoint(packed),
            "duplicate_order_or_shipment",
        )
        used.add(key)
        shipments |= packed
        links[link.order] = link
    need(links, "empty_mapping")
    return shop, links
