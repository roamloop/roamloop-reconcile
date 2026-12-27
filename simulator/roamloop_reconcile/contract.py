"""Small, closed input language for local replay. No callback, SQL, URL or file parameters."""

from __future__ import annotations

import json
import re
from typing import Any

VERSION = "reconcile/v0"
POLICIES = ("native", "native_fenced", "reconcile")
SERVICES = {
    "order": ("merchant", "wms", "payment", "notification"),
    "calendar": ("calendar", "crm", "reminder", "notification"),
}
WRITES = {
    "order": ("wms.cancel", "wms.ship", "merchant.cancel", "payment.refund", "notification.send"),
    "calendar": (
        "calendar.move",
        "calendar.cancel",
        "crm.sync",
        "reminder.sync",
        "notification.send",
    ),
}
MAX_AMOUNT = 10**10
MAX_TICK = 10**6
DURABLE = ("request_id", "episode_id", "expected_revision")


def require(condition: object, detail: str) -> None:
    if not condition:
        raise ValueError(detail)


def fields(obj, required=(), optional=()):
    require(isinstance(obj, dict), "expected a JSON object")
    require(not set(required).difference(obj), "a required field is missing")
    require(not set(obj).difference(required, optional), "unexpected field")


def code(value: object, field: str = "id") -> str:
    require(
        isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}", value),
        f"invalid {field}",
    )
    return value


def integer(value, minimum=0, maximum=MAX_AMOUNT, name="amount"):
    require(type(value) is int and minimum <= value <= maximum, f"invalid integer {name}")
    return value


def boolean(value, field="flag"):
    require(type(value) is bool, f"invalid boolean {field}")
    return value


def currency(value):
    require(isinstance(value, str) and re.fullmatch("[A-Z]{3}", value), "invalid currency")
    return value


def choice(value, allowed, name="option"):
    require(isinstance(value, str) and value in allowed, f"invalid {name}")
    return value


def dumps(value) -> str:
    return json.dumps(value, allow_nan=False, separators=(",", ":"), sort_keys=True)


def loads(text: str):
    def unique(pairs):
        out = {}
        for k, v in pairs:
            require(k not in out, "duplicate JSON key")
            out[k] = v
        return out

    def reject(_):
        raise ValueError("non-finite JSON number")

    return json.loads(text, object_pairs_hook=unique, parse_constant=reject)


def fixture(spec: str | dict) -> dict:
    if isinstance(spec, str):
        spec = {"kind": spec}
    require(isinstance(spec, dict), "fixture must be order, calendar or an object")
    kind = choice(spec.get("kind"), SERVICES, "fixture kind")
    common = {"kind": kind, "review_after": 6, "notify_delay": 1}
    if kind == "order":
        initial = {
            "order_id": 701,
            "shipment_id": "S-701",
            "parent": "TX-701",
            "currency": "USD",
            "captured": 12900,
            "refunded": 0,
            "warehouse": "open",
            "merchant": "open",
            "wms_delay": 1,
            "merchant_delay": 1,
            "payment_delay": 1,
            "instrument_revision": 1,
            "wms_reply": "accept",
        }
    else:
        initial = {"slot": "Tue", "other_slot": "Sat", "unavailable": [], "replace_id": True}
    f = common | initial
    fields(spec, ("kind",), f)
    f.update(spec)
    integer(f["review_after"], 1, MAX_TICK, "review_after")
    integer(f["notify_delay"], 0, MAX_TICK, "notify_delay")
    if kind == "order":
        integer(f["order_id"], 1, 2**53 - 1, "order_id")
        code(f["parent"], "parent")
        code(f["shipment_id"], "shipment_id")
        currency(f["currency"])
        integer(f["captured"], 1)
        integer(f["refunded"], 0, f["captured"])
        integer(f["instrument_revision"], 0, MAX_TICK, "instrument_revision")
        choice(f["warehouse"], ("open", "locked", "picked", "shipped", "cancelled"), "warehouse")
        choice(f["merchant"], ("open", "cancelled"), "merchant")
        for key in ("wms_delay", "merchant_delay", "payment_delay"):
            integer(f[key], 1, MAX_TICK, key)
        choice(f["wms_reply"], ("accept", "reject", "hold"), "wms_reply")
    else:
        code(f["slot"], "slot")
        code(f["other_slot"], "other_slot")
        require(
            isinstance(f["unavailable"], list) and len(f["unavailable"]) <= 96,
            "unavailable must be a list of slots",
        )
        for s in f["unavailable"]:
            code(s, "unavailable slot")
        boolean(f["replace_id"], "replace_id")
    return f


def goal(event: dict, f: dict) -> dict:
    is_order = f["kind"] == "order"
    op = choice(
        event.get("op"),
        ("cancel", "ship", "refund", "hold") if is_order else ("cancel", "move", "hold"),
        "intent operation",
    )
    optional = ["notify"]
    if op == "move":
        optional += ["slot"]
    if is_order and op in ("cancel", "refund"):
        optional += ["refund_to", "currency", "parent"]
    fields(event, ("type", "id", "version", "op"), optional)
    g = {
        "id": code(event["id"]),
        "version": integer(event["version"], 1, 2**53 - 1, "version"),
        "op": op,
        "notify": boolean(event.get("notify", op != "hold"), "notify"),
    }
    if op == "hold":
        require(not g["notify"], "hold cannot request a message")
    if op == "move":
        g["slot"] = code(event.get("slot"), "slot")
    if is_order and op in ("cancel", "refund"):
        if op == "refund":
            require("refund_to" in event, "refund requires a cumulative target")
        if "refund_to" in event:
            g.update(
                refund_to=integer(event["refund_to"], 1),
                currency=currency(event.get("currency", f["currency"])),
                parent=code(event.get("parent", f["parent"]), "parent"),
            )
        else:
            require(
                "currency" not in event and "parent" not in event,
                "payment fields require a refund target",
            )
    return g


def prepared(action: dict) -> tuple[dict, dict]:
    require(
        isinstance(action, dict) and all(isinstance(k, str) for k in action),
        "action must be an object",
    )
    meta = {k: action[k] for k in DURABLE if k in action}
    for k in ("request_id", "episode_id"):
        if k in meta:
            code(meta[k], k)
    if "expected_revision" in meta:
        integer(meta["expected_revision"], 0, 2**53 - 1, "expected_revision")
    try:
        raw = dumps({k: v for k, v in action.items() if k not in meta})
        require(len(raw) <= 32768, "step too large")
    except (RecursionError, TypeError) as exc:
        raise ValueError("invalid step payload") from exc
    a = loads(raw)
    code(a.get("type"), "type")
    return meta, a


def blank_metrics() -> dict[str, Any]:
    return {
        "reads": 0,
        "reads_unavailable": 0,
        "attempts": 0,
        "accepted": 0,
        "replays": 0,
        "write_conflicts": 0,
        "lost_acks": 0,
        "crashes": 0,
        "dropped": 0,
        "abandoned": 0,
        "manual_entries": 0,
        "observed_duplicates": 0,
        "delayed_events": 0,
        "stale_intents": 0,
        "polls": 0,
    }
