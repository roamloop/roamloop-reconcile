"""A conclusion is scoped to a versioned allocation, never a command to a warehouse."""

from __future__ import annotations
from collections import Counter
from .contracts import instant
from .fence import ReadFence, digest_at as stamp


def observe(reader, link, *, trigger=None, cancel_hint=False, previous=None, checkpoint=None):
    """Interleave reads and retain each side independently, including partial pages."""
    memory = {} if previous is None else previous
    fence = ReadFence(link, memory, checkpoint or (lambda: None))

    def pair():
        store = reader.store(link, fence=fence)
        fence.store_complete(store)
        warehouse = reader.warehouse(link, fence=fence)
        fence.warehouse_complete(warehouse)
        result, update, retry = evaluate(
            link,
            store,
            warehouse,
            trigger=trigger,
            cancel_hint=cancel_hint,
            previous=memory,
            extra_reasons=fence.objections,
        )
        memory.update(update)
        return (store, warehouse), result, retry

    first, _, _ = pair()
    fence.persist()
    second, result, retry = pair()
    if first != second:
        result.update(
            outcome="review",
            cancel_clear=False,
            reasons=sorted(set(result["reasons"]) | {"movement_during_read"}),
        )
        retry = True
    return result, memory, retry


def evaluate(link, store, wms, *, trigger=None, cancel_hint=False, previous=None, extra_reasons=()):
    previous = previous or {}
    if trigger:
        trigger = instant(trigger)
    reasons = set(extra_reasons)
    if previous.get("interrupted_read"):
        reasons.add("interrupted_read")
    changes = []
    clock = {}
    before = previous.get("observed", {})
    fs = store["fulfillments"]
    lines = store["lines"]
    parcels = wms["parcels"]
    clock["order"] = stamp(store["at"], store["cancelled"])
    for fid, fo in fs.items():
        clock[f"fo:{fid}"] = stamp(
            fo["at"], [fo, sorted((k, v) for k, v in lines.items() if v["fo"] == fid)]
        )
    for sid, p in parcels.items():
        clock[f"shipment:{sid}"] = stamp(p["at"], [p["status"], sorted(p["items"].items())])
    if trigger and store["at"] < trigger:
        reasons.add("shop_behind_event")
    if store["cancelled"] and store["cancelled"] > store["at"]:
        reasons.add("inconsistent_shop_clock")
    if (previous.get("cancel_seen") or cancel_hint) and not store["cancelled"]:
        reasons.add("cancellation_not_visible")
    history = dict(before)
    for key, (time, digest) in clock.items():
        old = before.get(key)
        if old and time < old[0]:
            reasons.add("clock_regression")
        elif old and old[0] == time and old[1] != digest:
            reasons.add("same_clock_different_facts")
        else:
            history[key] = [time, digest]
    if set(before) - clock.keys():
        reasons.add("previous_entity_missing")
    expected_lines = {}
    expected_items = {}
    totals = Counter()
    for a in link.allocations:
        expected_lines[a.fo_line] = (a.fo, a.order_line)
        totals[a.fo_line] += a.qty
        expected_items.setdefault(a.shipment, {})[a.product, a.inventory] = a.qty
    exp_fos = {a.fo for a in link.allocations}

    def different(label, expected, received):
        missing = sorted(set(expected) - set(received))
        extra = sorted(set(received) - set(expected))
        if missing or extra:
            reasons.add(label + "_set_changed")
            changes.append({"kind": label, "missing": missing, "unexpected": extra})

    different("fulfillment", exp_fos, fs)
    different("store_line", expected_lines, lines)
    different("shipment", expected_items, parcels)
    for lid in sorted(expected_lines.keys() & lines.keys()):
        ln = lines[lid]
        if (ln["fo"], ln["order_line"]) != expected_lines[lid] or totals[lid] != ln["total"]:
            reasons.add("store_line_changed")
            changes.append(
                {
                    "kind": "store_line",
                    "id": lid,
                    "expected": [*expected_lines[lid], totals[lid]],
                    "seen": [ln["fo"], ln["order_line"], ln["total"]],
                }
            )
    # Once cancellation is in scope, any completed parcel remains a case for a human.
    # Evidence from older receipts is retained, even when a later fetch omits that parcel.
    held = [
        {"fulfillment": k, "ids": v["holds"]}
        for k, v in sorted(fs.items())
        if v["holds"] or v["status"] == "ON_HOLD"
    ]
    if held:
        reasons.add("store_hold_remaining")
    completed = set(previous.get("completed", []))
    cancelled = bool(store["cancelled"] or cancel_hint or previous.get("cancel_seen"))
    if cancelled and any(f["status"] != "CANCELLED" for f in fs.values()):
        reasons.add("fulfillment_not_cancelled")
    if cancelled and any(ln["remaining"] for ln in lines.values()):
        reasons.add("store_units_remaining")
    if wms.get("ordered") is not None:
        quantities = Counter()
        for a in link.allocations:
            quantities[a.product] += a.qty
        if dict(quantities) != wms["ordered"]:
            reasons.add("warehouse_order_units_changed")
    if cancelled and wms["status"] != "Cancelled":
        reasons.add("warehouse_order_not_cancelled")
    if not cancelled and (
        any(f["status"] == "CANCELLED" for f in fs.values()) or wms["status"] == "Cancelled"
    ):
        reasons.add("partial_or_unconfirmed_cancel")
    rows = []
    for sid in sorted(parcels):
        p = parcels[sid]
        state = p["status"]
        if state == "Completed":
            completed.add(sid)
        if state == "On Hold":
            reasons.add("warehouse_hold_remaining")
        if state == "Exception":
            reasons.add("warehouse_exception")
        if cancelled and state != "Cancelled":
            reasons.add("shipment_not_cancelled")
        if not cancelled and state == "Cancelled":
            reasons.add("partial_or_unconfirmed_cancel")
        # Cross-provider timestamps serve only as a reason to abstain. Do not infer event order.
        if cancelled and p["at"] < max(trigger or "", store["cancelled"] or ""):
            reasons.add("warehouse_before_trigger")
        expected = expected_items.get(sid, {})
        actual = p["items"]
        if expected != actual:
            reasons.add("inventory_changed")
        units = []
        for k in sorted(expected.keys() | actual.keys()):
            units.append(
                dict(product=k[0], inventory=k[1], expected=expected.get(k), observed=actual.get(k))
            )
        rows.append(dict(id=sid, status=state, at=p["at"], items=units))
    if cancelled and previous.get("fulfilled_order_seen"):
        reasons.add("warehouse_fulfillment_seen")
    if cancelled and completed:
        reasons.add("completion_seen")
    # A previously observed scope expansion must not disappear on a later partial read.
    # Drifts in item identity or quantity require a new allocation and an explicit review.
    drift = bool(
        changes or "inventory_changed" in reasons or "warehouse_order_units_changed" in reasons
    )
    if previous.get("drift") and not drift:
        reasons.add("previous_scope_change")
    memory = dict(
        observed=history,
        cancel_seen=cancelled,
        completed=sorted(completed),
        drift=bool(drift or previous.get("drift")),
    )
    transient = {
        "shop_behind_event",
        "cancellation_not_visible",
        "clock_regression",
        "same_clock_different_facts",
        "warehouse_before_trigger",
    }
    outcome = "review" if reasons else ("observed_cancelled" if cancelled else "observed_only")
    result = dict(
        outcome=outcome,
        cancel_clear=outcome == "observed_cancelled",
        reasons=sorted(reasons),
        binding=link.signature,
        trigger=trigger,
        store_at=store["at"],
        cancelled_at=store["cancelled"],
        store_holds=held,
        fulfillments=[dict(id=x, **v) for x, v in sorted(fs.items())],
        store_lines=[dict(id=x, **v) for x, v in sorted(lines.items())],
        warehouse_status=wms["status"],
        shipments=rows,
        completed_seen=sorted(completed),
        changes=changes,
    )
    return result, memory, bool(reasons and reasons <= transient)
