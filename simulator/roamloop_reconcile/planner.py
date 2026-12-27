"""Shared domain rules for every policy. Decisions consume service views, never simulator truth."""

from __future__ import annotations

from typing import Protocol

from .providers import ledger


class ServicePorts(Protocol):
    @property
    def clock(self) -> int: ...
    def read(self, name: str) -> dict | None: ...
    def submit(self, command: dict) -> str: ...


class Pause(Exception):
    def __init__(self, reason, *, owner="worker", manual=False):
        self.reason = reason
        self.owner = owner
        self.manual = manual


class Planner:
    def __init__(self, controller, ports: ServicePorts):
        self.c = controller
        self.goal = controller["goal"]
        self.ports = ports
        self.views = {}

    def read(self, name):
        if name not in self.views:
            obj = self.ports.read(name)
            self.c["last_read"][name] = {"at": self.ports.clock, "available": obj is not None}
            if obj is None:
                raise Pause("read_unavailable:" + name, owner=name)
            self.c["observed"][name] = obj
            if name in self.c["inflight"]:
                if (
                    (name == "wms" and obj["request"] != "pending")
                    or (name == "merchant" and obj["status"] != "cancelling")
                    or (
                        name == "payment"
                        and not any(r["status"] == "pending" for r in obj["entries"])
                    )
                ):
                    del self.c["inflight"][name]
            if obj["edit"] != self.c["approved"].get(name, 0):
                raise Pause("review_edit:" + name, owner="operator", manual=True)
            self.views[name] = obj
        return self.views[name]

    def command(self, write: str, body: dict):
        service = write.split(".")[0]
        version = self.goal["version"]
        key = f"v{version}:{write}"
        if service != "notification":
            key += f":r{self.views[service]['rev']}"
        delay = self.c["notify_delay"] if service == "notification" else 0
        return {
            "write": write,
            "version": version,
            "key": key,
            "body": body,
            "read_set": {k: v["rev"] for k, v in self.views.items()},
            "due": self.ports.clock + delay,
        }

    def evaluate(self):
        g = self.goal
        if g is None:
            raise Pause("await_intent")
        if g["op"] == "hold":
            raise Pause("await_new_intent", owner="operator")
        if self.c["kind"] == "order":
            outcome, todo = self._order()
        else:
            outcome, todo = self._calendar()
        if todo:
            return todo
        if not g["notify"]:
            return None
        expected = {"version": g["version"], "for": g["id"], **outcome}
        messages = [n for n in self.read("notification")["sent"] if n["version"] == g["version"]]
        if not messages:
            return self.command("notification.send", expected)
        if len(messages) != 1 or any(messages[0].get(k) != v for k, v in expected.items()):
            raise Pause("review_prior_notice", owner="operator", manual=True)
        return None

    def _carry_over(self, op):
        if self.c["policy"] != "reconcile":
            return
        if op == "refund" and ({"merchant", "wms"} & self.c["touched"].keys()):
            w, m = self.read("wms"), self.read("merchant")
            if w["request"] == "pending" or m["status"] == "cancelling":
                raise Pause("await_prior_stop", owner="merchant")
            if (w["phase"] == "cancelled") != (m["status"] == "cancelled"):
                raise Pause("prior_stop_incomplete", owner="merchant", manual=True)
        if op == "cancel":
            p = self.read("payment")
            amounts = ledger(p)
            if amounts is None or sum(amounts) > p["captured"]:
                raise Pause("review_prior_refund", owner="payments", manual=True)
            if amounts[1]:
                raise Pause("await_prior_refund", owner="payments")

    def _order(self):
        g = self.goal
        op = g["op"]
        result = {"outcome": {"ship": "shipped", "cancel": "cancelled", "refund": "refunded"}[op]}
        if "refund_to" in g:
            scope = self.c["scope"]
            if (
                g["parent"] != scope["parent"]
                or g["currency"] != scope["currency"]
                or not scope["refunded"] <= g["refund_to"] <= scope["captured"]
            ):
                raise Pause("payment_identity_or_limit", owner="payments", manual=True)
            if op == "cancel":
                prior = self.read("payment")
                booked = ledger(prior)
                if booked is None or sum(booked) > g["refund_to"]:
                    raise Pause("payment_target_conflict", owner="payments", manual=True)
        if op == "ship":
            m = self.read("merchant")
            w = self.read("wms")
            if (
                m["status"] != "open"
                or w["request"] not in ("none", "rejected")
                or w["phase"] == "cancelled"
            ):
                raise Pause("shipment_conflict", owner="merchant", manual=True)
            p = self.read("payment")
            paid = ledger(p)
            if paid is None or paid[1] or paid[0] >= p["captured"]:
                raise Pause("shipment_payment_conflict", owner="payments", manual=True)
            if w["phase"] == "open":
                return None, self.command("wms.ship", {"shipment_id": w["shipment_id"]})
            if w["phase"] != "shipped":
                raise Pause("warehouse_has_control", owner="wms")
        if op == "cancel":
            # Stop the physical workflow first. A merchant cancellation alone cannot do this.
            w = self.read("wms")
            if w["phase"] in ("shipped", "picked"):
                raise Pause("cannot_stop:" + w["phase"], owner="returns", manual=True)
            if w["phase"] != "cancelled":
                if w["request"] == "rejected":
                    raise Pause("warehouse_rejected", owner="wms", manual=True)
                if w["request"] == "pending":
                    raise Pause("await_warehouse", owner="wms")
                if w["phase"] == "locked":
                    raise Pause("warehouse_locked", owner="wms", manual=True)
                return None, self.command("wms.cancel", {"shipment_id": w["shipment_id"]})
            m = self.read("merchant")
            if m["status"] == "cancelling":
                raise Pause("await_merchant_job", owner="merchant")
            if m["status"] != "cancelled":
                return None, self.command("merchant.cancel", {"order_id": m["order_id"]})
        self._carry_over(op)
        if "refund_to" in g:
            p = self.read("payment")
            target = g["refund_to"]
            amounts = ledger(p)
            if (
                g["parent"] != p["parent"]
                or g["currency"] != p["currency"]
                or amounts is None
                or target > p["captured"]
            ):
                raise Pause("payment_identity_or_limit", owner="payments", manual=True)
            settled, pending = amounts
            if settled + pending > target:
                raise Pause("target_below_committed", owner="payments", manual=True)
            if pending:
                raise Pause("await_settlement", owner="payments")
            if target != settled:
                rid = f"rl-v{g['version']}-r{p['rev']}"
                if any(row["id"] == rid for row in p["entries"]):
                    raise Pause("refund_reference_collision", owner="payments", manual=True)
                return None, self.command(
                    "payment.refund",
                    {
                        "id": rid,
                        "parent": p["parent"],
                        "currency": p["currency"],
                        "amount": target - settled,
                    },
                )
            result.update(refund_to=settled, currency=p["currency"])
        return result, None

    def _calendar(self):
        g = self.goal
        c = self.read("calendar")
        # A stable root is necessary even with a provider that replaces the UID on a move.
        uid = "A"
        visited = set()
        while uid in c["chain"] and uid not in visited:
            visited.add(uid)
            a = c["chain"][uid]
            if a["status"] != "rescheduled":
                break
            uid = a["successor"]
        else:
            raise Pause("broken_booking_chain", owner="calendar", manual=True)
        if uid != c["current"]:
            raise Pause("booking_not_visible", owner="calendar")
        if g["op"] == "cancel":
            if a["status"] == "active":
                return None, self.command("calendar.cancel", {"uid": uid})
            outcome = {"outcome": "cancelled", "uid": uid}
        elif a["status"] != "active":
            # An older cancellation already committed. Do not leave its reminder running.
            outcome = None
        else:
            desired = g["slot"]
            if a["slot"] != desired and desired not in c["unavailable"]:
                return None, self.command("calendar.move", {"uid": uid, "slot": desired})
            outcome = {
                "outcome": "scheduled" if a["slot"] == desired else "unchanged",
                "uid": uid,
                "slot": a["slot"],
            }
        reminder = a if a["status"] == "active" else None
        repairs = [("crm", a), ("reminder", reminder)]
        if reminder is None:
            repairs.reverse()
        missing = None
        for name, value in repairs:
            try:
                projection = self.read(name)
            except Pause as p:
                # One unavailable projection should not starve the other.
                if not missing or p.manual:
                    missing = p
                continue
            if value != projection["a"]:
                return None, self.command(name + ".sync", {"a": value})
        if missing:
            raise missing
        if outcome is None:
            raise Pause("no_live_booking", owner="calendar", manual=True)
        return outcome, None
