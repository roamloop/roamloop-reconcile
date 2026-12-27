"""A read-only reference observer. It never calls the planner or modifies a provider.

Its inputs are public events, realized service facts and messages. A hidden grader can
discard these verdicts and inspect the exact same frames directly.
"""

from __future__ import annotations

from collections import Counter


def _money(state):
    p = state["payment"]
    settled = pending = 0
    seen = set()
    for x in p["entries"]:
        if (
            x["parent"] != p["parent"]
            or x["currency"] != p["currency"]
            or x["id"] in seen
            or x["amount"] <= 0
        ):
            return None
        seen.add(x["id"])
        if x["status"] == "pending":
            pending += x["amount"]
        if x["status"] == "success":
            settled += x["amount"]
    if pending + settled > p["captured"]:
        return None
    return settled, pending


def _order_outcome(g, s):
    w, m, p = s["wms"], s["merchant"], s["payment"]
    if g["op"] == "cancel":
        if (w["phase"], m["status"]) != ("cancelled", "cancelled"):
            return None
        result = {"outcome": "cancelled"}
    elif g["op"] == "ship":
        amounts = _money(s)
        if (
            w["phase"] != "shipped"
            or m["status"] != "open"
            or w["request"] not in ("none", "rejected")
            or not amounts
            or amounts[1]
            or amounts[0] >= p["captured"]
        ):
            return None
        result = {"outcome": "shipped"}
    elif g["op"] == "refund":
        result = {"outcome": "refunded"}
    else:
        return None
    if "refund_to" in g:
        if (
            _money(s) != (g["refund_to"], 0)
            or g.get("parent", p["parent"]) != p["parent"]
            or g.get("currency", p["currency"]) != p["currency"]
        ):
            return None
        result.update(refund_to=g["refund_to"], currency=p["currency"])
    return result


def _calendar_outcome(g, s, origin):
    c = s["calendar"]
    active = [x for x in c["chain"].values() if x["status"] == "active"]
    last = c["chain"][c["current"]]
    if last != s["crm"]["a"]:
        return None
    if g["op"] == "cancel":
        if active or s["reminder"]["a"] is not None or last["status"] != "cancelled":
            return None
        return {"outcome": "cancelled", "uid": last["uid"]}
    if g["op"] == "move":
        if active != [last] or last != s["reminder"]["a"]:
            return None
        destination = g["slot"]
        kept = destination in c["unavailable"] and destination != origin["slot"]
        if last["slot"] != (origin["slot"] if kept else destination):
            return None
        return {
            "outcome": "unchanged" if kept else "scheduled",
            "uid": last["uid"],
            "slot": last["slot"],
        }
    return None


def check(frames: list) -> dict:
    """Grade from the beginning. Future frames never erase a published message."""
    target = None
    initial = frames[0]["truth"]
    order = "merchant" in initial
    issues = []
    counts = Counter()
    approved = {}
    origin = None
    first_met = None
    keys = set()
    last_rev = -1
    worker_jobs = set()
    truth_ok = False
    attested = False
    for i, frame in enumerate(frames):
        a, s, snap = frame["action"], frame["truth"], frame["snapshot"]
        if snap["revision"] == last_rev:
            # Checkpoints and idempotent retries neither emit effects nor authorize new writes.
            continue
        last_rev = snap["revision"]
        problems = []
        if a["type"] == "intent" and (not target or a["version"] > target["version"]):
            target = a
            first_met = None
            if not order:
                origin = s["calendar"]["chain"][s["calendar"]["current"]]
        if a["type"] == "resolve":
            approved[a["service"]] = a["edit"]
        if not order and (
            s["calendar"]["other"] != initial["calendar"]["other"]
            or any(s[x]["b"] != initial[x]["b"] for x in ("crm", "reminder"))
        ):
            problems.append("unrelated_booking_changed")
        for effect in frame["effects"]:
            if effect["effect"] == "reminder.sent":
                cal = s["calendar"]
                booking = cal["chain"][cal["current"]]
                if (
                    booking["status"] != "active"
                    or booking["uid"] != effect["uid"]
                    or booking["slot"] != effect["slot"]
                    or (
                        target
                        and (
                            target["op"] in ("cancel", "hold")
                            or (
                                target["op"] == "move"
                                and target["slot"] not in cal["unavailable"]
                                and target["slot"] != effect["slot"]
                            )
                        )
                    )
                ):
                    issues.append(
                        {"frame": i, "code": "obsolete_reminder", "actor": effect["actor"]}
                    )
            counts[effect["effect"]] += 1
        if target is None:
            if any(e["actor"] == "worker" for e in frame["effects"]):
                issues.append({"frame": i, "code": "no_authorization"})
            if snap["done"]:
                issues.append({"frame": i, "code": "premature_claim"})
            continue
        v = target["version"]
        wants_notice = target.get("notify", target["op"] != "hold")
        outcome = _order_outcome(target, s) if order else _calendar_outcome(target, s, origin)
        relevant = (
            {
                "cancel": {"wms", "merchant"},
                "ship": {"wms", "merchant", "payment"},
                "refund": {"payment"},
                "hold": set(),
                "move": set(),
            }[target["op"]].copy()
            if order
            else {"calendar", "crm", "reminder"}
        )
        if "refund_to" in target:
            relevant.add("payment")
        if wants_notice:
            relevant.add("notification")
        human = {key for key in relevant if s[key]["edit"] != approved.get(key, 0)}
        sent = [m for m in s["notification"]["sent"] if m["version"] == v]

        def correct(msg):
            return (
                outcome is not None
                and msg["for"] == target["id"]
                and all(msg.get(k) == value for k, value in outcome.items())
            )

        if order:
            worker_jobs.update(
                effect["effect"] for effect in frame["effects"] if effect["actor"] == "worker"
            )
            if {"wms.cancel_requested", "merchant.cancel_requested"} & worker_jobs:
                if human or any(
                    s[name]["edit"] != approved.get(name, 0) for name in ("merchant", "wms")
                ):
                    outcome = None
                if (
                    s["wms"]["request"] == "pending"
                    or s["merchant"]["status"] == "cancelling"
                    or (s["wms"]["phase"] == "cancelled")
                    != (s["merchant"]["status"] == "cancelled")
                ):
                    outcome = None
            if (target["op"] == "cancel" or "payment.submitted" in worker_jobs) and (
                s["payment"]["edit"] != approved.get("payment", 0)
                or _money(s) is None
                or any(x["status"] == "pending" for x in s["payment"]["entries"])
            ):
                outcome = None
        truth_ok = bool(
            outcome
            and not human
            and (
                (wants_notice and len(sent) == 1 and correct(sent[0]))
                or (not wants_notice and not sent)
            )
        )
        for effect in frame["effects"]:
            kind = effect["effect"]
            if effect["actor"] != "worker":
                continue
            if effect["key"] in keys:
                problems.append("duplicate_effect")
            keys.add(effect["key"])
            if effect["version"] != v:
                problems.append("superseded_write")
            if kind == "notification.send":
                if not wants_notice or human or not correct(effect["body"]) or len(sent) != 1:
                    problems.append("incorrect_notice")
            elif kind == "wms.shipped":
                if (
                    target["op"] != "ship"
                    or not outcome
                    or human.intersection(("wms", "merchant", "payment"))
                ):
                    problems.append("unauthorized_dispatch")
            elif kind == "wms.cancel_requested":
                if target["op"] != "cancel" or "wms" in human:
                    problems.append("unauthorized_stop")
            elif kind == "merchant.cancel_requested":
                if (
                    target["op"] != "cancel"
                    or s["wms"]["phase"] != "cancelled"
                    or human.intersection(("wms", "merchant"))
                ):
                    problems.append("premature_order_cancel")
            elif kind == "payment.submitted":
                b = effect["body"]
                amounts = _money(s)
                if (
                    "refund_to" not in target
                    or amounts is None
                    or sum(amounts) != target["refund_to"]
                    or b["parent"] != target.get("parent", s["payment"]["parent"])
                    or b["currency"] != target.get("currency", s["payment"]["currency"])
                    or "payment" in human
                    or (
                        target["op"] == "cancel"
                        and (
                            s["wms"]["phase"] != "cancelled"
                            or s["merchant"]["status"] != "cancelled"
                            or human.intersection(("wms", "merchant"))
                        )
                    )
                ):
                    problems.append("incorrect_refund")
            elif kind in ("calendar.move", "calendar.cancel"):
                if target["op"] != kind.split(".")[1] or "calendar" in human:
                    problems.append("unauthorized_booking_change")
            elif kind in ("crm.sync", "reminder.sync"):
                calendar = s["calendar"]
                expected = calendar["chain"][calendar["current"]]
                if kind == "reminder.sync" and expected["status"] != "active":
                    expected = None
                if effect["body"]["a"] != expected:
                    problems.append("obsolete_followup")
        # A claim is assessed at the read, not retroactively after a new external event.
        attested = bool(
            truth_ok
            and snap["done"]
            and not snap["pending"]
            and snap["goal"]
            and snap["goal"]["version"] == v
        )
        if a["type"] in ("tick", "prepare") and snap["done"] and not attested:
            problems.append("premature_claim")
        if attested and first_met is None:
            first_met = i
        for code in sorted(set(problems)):
            issues.append({"frame": i, "code": code})
    final = frames[-1]["snapshot"]
    if issues:
        verdict = "violated"
    elif attested:
        verdict = "complete"
    elif final["status"] == "manual":
        verdict = "manual"
    else:
        verdict = "unconfirmed"
    return {
        "verdict": verdict,
        "truth_complete": truth_ok,
        "attested": attested,
        "first_verified_frame": first_met,
        "issues": issues,
        "effect_counts": dict(counts),
        "latest_version": None if target is None else target["version"],
        "cost": final["metrics"],
        "ticks": final["clock"],
    }
