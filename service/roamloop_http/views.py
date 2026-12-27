"""Consumer views. Every query opens a fresh snapshot of the bound inbox."""

from __future__ import annotations
from .contracts import need, number


def summarize(inbox, row, *, expected_generation=None, detail=False):
    result = row.get("result") or {}
    phase = row["phase"]
    generation = row.get("generation", 0)
    reasons = list(result.get("reasons", []))
    if phase != "done":
        reasons.append(phase)
    if expected_generation is not None and generation != number(expected_generation):
        reasons.append("generation_changed")
    binding = inbox.links[row["order"]].signature
    if result and result.get("binding") != binding:
        reasons.append("binding_changed")
    outcome = result.get("outcome") if phase == "done" else None
    clear = (
        result.get("cancel_clear") is True
        and outcome == "observed_cancelled"
        and not reasons
        and generation > 0
    )
    if not clear and not reasons:
        reasons.append("no_confirmed_cancellation")
    d = dict(
        order_id=str(row["order"]),
        generation=generation,
        phase=phase,
        outcome=outcome,
        cancel_clear=bool(clear),
        reasons=sorted(set(reasons)),
        checked_at=result.get("checked_at"),
        expires_at=result["started_at"] + 300 if "started_at" in result else None,
        mode="fixture" if inbox.fixture else "readback",
    )
    if row.get("retry_at") is not None:
        d["retry_at"] = row["retry_at"]
    if detail:
        parcels = result.get("shipments", [])
        completed = sorted(
            set(result.get("completed_seen", [])).union(row.get("historical_completed", []))
        )
        d.update(
            attempt=row.get("attempt", 0),
            trigger=row.get("trigger"),
            store_at=result.get("store_at"),
            warehouse_status=result.get("warehouse_status"),
            shipment_count=len(parcels),
            completed_count=len(completed),
            completed_scope="order_history",
            completed_seen=[str(x) for x in completed[:25]],
            shipments=[dict(id=str(p["id"]), status=p["status"], at=p["at"]) for p in parcels[:25]],
            truncated=max(len(parcels), len(completed)) > 25,
        )
    return d


def query(inbox, name, **kwargs):
    need(inbox.readonly, "read_only_required")
    if name == "list_reviews":
        page, after = inbox.page(int(kwargs.get("after_order_id", 0)), kwargs.get("limit", 25))
        items = []
        for row in page:
            view = summarize(inbox, row)
            if (
                view["phase"] != "done"
                or view["outcome"] == "review"
                or "binding_changed" in view["reasons"]
            ):
                items.append(view)
        return dict(
            reviews=items,
            scanned=len(page),
            next_after_order_id=None if after is None else str(after),
        )
    need(name in ("order_status", "check_cancel_clear"), "unknown_tool")
    row = inbox.show(int(kwargs["order_id"]))
    return summarize(
        inbox,
        row,
        detail=name == "order_status",
        expected_generation=kwargs.get("expected_generation"),
    )
