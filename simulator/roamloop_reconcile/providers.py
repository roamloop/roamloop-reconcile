"""Deterministic service doubles. They own facts, idempotency receipts and the effect history.

An order channel cannot cancel a shipment. An accepted request is not a final state.
A service can condition its own write on its revision. No cross-service transaction is assumed.
"""

from __future__ import annotations

from copy import deepcopy

from .contract import (
    MAX_TICK,
    SERVICES,
    WRITES,
    boolean,
    choice,
    code,
    currency,
    fields,
    integer,
    require,
)


def services_for(f):
    if f["kind"] == "order":
        entries = []
        if f["refunded"]:
            entries.append(
                {
                    "id": "prior",
                    "amount": f["refunded"],
                    "parent": f["parent"],
                    "currency": f["currency"],
                    "status": "success",
                    "due": None,
                }
            )
        services = {
            "merchant": {"order_id": f["order_id"], "status": f["merchant"], "due": None},
            "wms": {
                "shipment_id": f["shipment_id"],
                "phase": f["warehouse"],
                "request": "none",
                "due": None,
            },
            "payment": {
                "parent": f["parent"],
                "captured": f["captured"],
                "currency": f["currency"],
                "instrument_revision": f["instrument_revision"],
                "entries": entries,
            },
        }
    else:
        a = {"uid": "A", "slot": f["slot"], "status": "active"}
        b = {"uid": "B", "slot": f["other_slot"], "status": "active"}
        services = {
            "calendar": {
                "current": "A",
                "chain": {"A": a},
                "other": b,
                "unavailable": f["unavailable"],
            },
            "crm": {"a": deepcopy(a), "b": deepcopy(b)},
            "reminder": {"a": deepcopy(a), "b": deepcopy(b), "released": {}},
        }
    services["notification"] = {"sent": []}
    return {name: {"rev": 1, "edit": 0, **data} for name, data in services.items()}


def fresh_world(f):
    return {
        "clock": 0,
        "step": 0,
        "services": services_for(f),
        "offline": {},
        "lag": {},
        "faults": {},
        "receipts": {},
        "effects": [],
    }


def ledger(payment):
    """Total confirmed and in flight on the captured transaction, in integer minor units."""
    actual = pending = 0
    for row in payment["entries"]:
        if (row["parent"], row["currency"]) != (payment["parent"], payment["currency"]):
            return None
        if row["status"] == "success":
            actual += row["amount"]
        if row["status"] == "pending":
            pending += row["amount"]
    return actual, pending


def new_booking(calendar, slot, replace):
    old = calendar["chain"][calendar["current"]]
    if replace:
        uid = f"A-{len(calendar['chain']) + 1}"
        old.update(status="rescheduled", successor=uid)
        calendar["chain"][uid] = {"uid": uid, "slot": slot, "status": "active"}
        calendar["current"] = uid
    else:
        old.update(slot=slot)


class Providers:
    """Only the read, clock and submit ports are visible to the planner."""

    def __init__(self, f, world, metrics):
        self.f = f
        self.world = world
        self.svc = world["services"]
        self.metrics = metrics

    @property
    def clock(self):
        return self.world["clock"]

    def read(self, name):
        self.metrics["reads"] += 1
        if self.world["offline"].get(name) or self.world["lag"].get(name):
            self.metrics["reads_unavailable"] += 1
            return None
        return deepcopy(self.svc[name])

    def effect(self, name, *, actor="provider", command=None, **values):
        seq = len(self.world["effects"]) + 1
        item = {
            "seq": seq,
            "at": self.clock,
            "step": self.world["step"],
            "actor": actor,
            "effect": name,
            **deepcopy(values),
        }
        if command is not None:
            item.update(version=command["version"], key=command["key"])
        self.world["effects"].append(item)

    def change(self, name, values=None, *, human=False):
        service = self.svc[name]
        service["rev"] += 1
        if human:
            service["edit"] += 1
        if values:
            service.update(values)

    def advance(self, delta):
        integer(self.clock + delta, 0, 2**53 - 1, "clock")
        end = self.clock + delta
        if self.f["kind"] == "order":
            timers = [self.svc["wms"], self.svc["merchant"], *self.svc["payment"]["entries"]]
            due = {item["due"] for item in timers if item["due"] is not None}
            for t in sorted(time for time in due if time <= end):
                self.world["clock"] = t
                self._run_due()
        self.world["clock"] = end

    def _run_due(self):
        wms = self.svc["wms"]
        if wms["due"] is not None and self.clock >= wms["due"]:
            self.reply(self.f["wms_reply"])
        merchant = self.svc["merchant"]
        if merchant["due"] is not None and self.clock >= merchant["due"]:
            self.change(
                "merchant", {"status": "cancelled", "due": None, "completed_at": self.clock}
            )
            self.effect("merchant.cancelled")
        for row in self.svc["payment"]["entries"]:
            if row["due"] is not None and self.clock >= row["due"]:
                self.settle(row["id"], "success")

    def reply(self, answer):
        wms = self.svc["wms"]
        require(wms["request"] == "pending", "no pending warehouse request")
        if answer == "hold":
            self.change("wms", {"due": None})
            self.effect("wms.pending")
        elif answer == "accept" and wms["phase"] in ("open", "locked"):
            self.change("wms", {"phase": "cancelled", "request": "accepted", "due": None})
            self.effect("wms.stopped")
        else:
            self.change("wms", {"request": "rejected", "due": None})
            self.effect("wms.rejected")

    def settle(self, rid, status):
        row = next((e for e in self.svc["payment"]["entries"] if e["id"] == rid), None)
        require(row and row["status"] == "pending", "no such pending refund")
        row.update(status=status, due=None, completed_at=self.clock)
        self.change("payment", human=(status == "failed"))
        self.effect("payment." + status, entry=row)

    def inject(self, event):
        t = event["type"]
        if t in ("availability", "lag"):
            key = "up" if t == "availability" else "active"
            fields(event, ("type", "service", key))
            name = choice(event["service"], SERVICES[self.f["kind"]], "service")
            flag = boolean(event[key])
            if t == "availability":
                self.world["offline"][name] = not flag
            else:
                self.world["lag"][name] = flag
            return
        if t == "fault":
            fields(event, ("type", "target", "mode"))
            target = choice(event["target"], WRITES[self.f["kind"]], "fault target")
            modes = ["drop", "lost_ack", "crash_after", "reject"]
            if target == "wms.ship":
                modes += ["merchant_cancel_after_read", "wms_stop_after_read"]
            mode = choice(event["mode"], modes, "fault")
            self.world["faults"].setdefault(target, []).append(mode)
            return
        if t == "advance":
            fields(event, ("type", "ticks"))
            self.advance(integer(event["ticks"], 1, MAX_TICK, "ticks"))
            return
        require(t == "external", "unrecognized event")
        op = code(event.get("op"), "external operation")
        if op == "edit":
            fields(event, ("type", "op", "service"))
            name = choice(event["service"], SERVICES[self.f["kind"]], "service")
            self.change(name, human=True)
            self.effect("human.edit", actor="external", service=name)
        elif self.f["kind"] == "calendar":
            self._external_calendar(event, op)
        else:
            self._external_order(event, op)

    def _external_calendar(self, e, op):
        c = self.svc["calendar"]
        current = c["chain"][c["current"]]
        choice(op, ("reschedule", "calendar_cancel"), "calendar event")
        fields(e, ("type", "op", "slot") if op == "reschedule" else ("type", "op"))
        if op == "reschedule":
            code(e["slot"], "slot")
        if current["status"] != "active":
            self.effect("calendar.suppressed", actor="external", op=op)
            return
        if op == "reschedule":
            new_booking(c, e["slot"], self.f["replace_id"])
        else:
            current["status"] = "cancelled"
        self.change("calendar", human=True)
        self.effect("human." + op, actor="external", uid=c["current"])

    def _external_order(self, e, op):
        w = self.svc["wms"]
        p = self.svc["payment"]
        if op == "settle":
            fields(e, ("type", "op", "id", "status"))
            self.settle(code(e["id"]), choice(e["status"], ("success", "failed")))
            return
        if op == "refund":
            # Deliberately permit inconsistent imported statements. The client has to notice.
            fields(e, ("type", "op", "id", "amount"), ("currency", "parent", "status"))
            rid = code(e["id"])
            require(not any(x["id"] == rid for x in p["entries"]), "refund id already exists")
            row = {
                "id": rid,
                "amount": integer(e["amount"], 1),
                "currency": currency(e.get("currency", p["currency"])),
                "parent": code(e.get("parent", p["parent"])),
                "status": choice(e.get("status", "success"), ("pending", "failed", "success")),
                "due": None,
            }
            if row["status"] == "success":
                row["completed_at"] = self.clock
            p["entries"].append(row)
            self.change("payment", human=(row["status"] == "failed"))
            self.effect("payment.external", actor="external", entry=row)
            return
        fields(e, ("type", "op"))
        if op == "rotate":
            self.change("payment", {"instrument_revision": p["instrument_revision"] + 1})
            self.effect("payment.rotated", actor="external")
            return
        if op in ("accept", "reject"):
            if w["request"] == "pending":
                self.reply(op)
            else:
                self.effect("wms.suppressed", actor="external", op=op)
            return
        if op == "merchant_cancel":
            self.change(
                "merchant", {"status": "cancelled", "due": None, "completed_at": self.clock}
            )
            self.effect("merchant.cancelled", actor="external")
            return
        transitions = {
            "lock": (("open",), "locked"),
            "unlock": (("locked",), "open"),
            "pick": (("open", "locked"), "picked"),
            "dispatch": (("open", "locked", "picked"), "shipped"),
            "stop": (("open", "locked"), "cancelled"),
        }
        require(op in transitions, "unknown external order event")
        allowed, new_phase = transitions[op]
        if w["phase"] not in allowed:
            self.effect("wms.suppressed", actor="external", op=op)
            return
        change = {"phase": new_phase}
        if op == "stop":
            change.update(request="accepted", due=None)
        elif op in ("pick", "dispatch") and w["request"] == "pending":
            change.update(request="rejected", due=None)
        self.change("wms", change)
        self.effect("wms." + new_phase, actor="external")

    def release_reminder(self, rid, uid, slot, *, local):
        # A scheduled reminder is separate from a one-off change confirmation.
        target = self.svc["reminder"]
        old = target["released"].get(rid)
        if old:
            require(old == [uid, slot], "conflicting reminder delivery id")
            return "duplicate"
        if local and self.world["offline"].get("reminder"):
            return "unavailable"
        row = target["a"]
        if row is None or row["uid"] != uid or row["slot"] != slot:
            return "not_queued"
        target["released"][rid] = [uid, slot]
        self.change("reminder")
        self.effect(
            "reminder.sent", actor="scheduler" if local else "external", id=rid, uid=uid, slot=slot
        )
        return "sent"

    def submit(self, cmd):
        """Emulate a write, including the split between commitment and its acknowledgement."""
        name = cmd["write"]
        service = name.split(".")[0]
        m = self.metrics
        m["attempts"] += 1
        if self.world["offline"].get(service):
            return "unavailable"
        faults = self.world["faults"].get(name, [])
        fault = faults.pop(0) if faults else None
        if fault == "drop":
            m["dropped"] += 1
            return "unconfirmed"
        if fault == "reject":
            return "denied"
        key = cmd["key"]
        old = self.world["receipts"].get(key)
        if old is not None:
            require(old == cmd["body"], "provider idempotency key collision")
            m["replays"] += 1
        else:
            if fault == "merchant_cancel_after_read":
                # Deliberately interleave *after* even the final local check. No WMS fence
                # exists for a cancellation committed only at a different authority.
                self._external_order(
                    {"type": "external", "op": "merchant_cancel"}, "merchant_cancel"
                )
            elif fault == "wms_stop_after_read":
                # Counterfactual. The order owner obtains a stop at the physical release
                # authority before reporting the cancellation. The old revision is dead.
                self._external_order({"type": "external", "op": "stop"}, "stop")
                if self.svc["wms"]["phase"] == "cancelled":
                    self._external_order(
                        {"type": "external", "op": "merchant_cancel"}, "merchant_cancel"
                    )
            if self.svc[service]["rev"] != cmd["read_set"][service] or not self._apply(cmd):
                m["write_conflicts"] += 1
                return "conflict"
            self.world["receipts"][key] = deepcopy(cmd["body"])
            m["accepted"] += 1
        if fault in ("lost_ack", "crash_after"):
            m["lost_acks"] += 1
            if fault == "crash_after":
                m["crashes"] += 1
                return "interrupted"
            return "unconfirmed"
        return "ack"

    def _apply(self, cmd):
        name, b = cmd["write"], cmd["body"]
        service = name.split(".")[0]
        obj = self.svc[service]
        effect = name
        if name == "wms.cancel":
            if obj["phase"] != "open" or obj["request"] != "none":
                return False
            obj.update(request="pending", due=self.clock + self.f["wms_delay"])
            effect = "wms.cancel_requested"
        elif name == "wms.ship":
            if obj["phase"] != "open" or obj["request"] not in ("none", "rejected"):
                return False
            obj.update(phase="shipped")
            effect = "wms.shipped"
        elif name == "merchant.cancel":
            if obj["status"] != "open":
                return False
            obj.update(status="cancelling", due=self.clock + self.f["merchant_delay"])
            effect = "merchant.cancel_requested"
        elif name == "payment.refund":
            amounts = ledger(obj)
            if (
                amounts is None
                or amounts[1]
                or b["amount"] + amounts[0] > obj["captured"]
                or b["parent"] != obj["parent"]
                or b["currency"] != obj["currency"]
                or any(row["id"] == b["id"] for row in obj["entries"])
            ):
                return False
            obj["entries"].append(
                {**b, "status": "pending", "due": self.clock + self.f["payment_delay"]}
            )
            effect = "payment.submitted"
        elif name in ("calendar.move", "calendar.cancel"):
            existing = obj["chain"][obj["current"]]
            if existing["status"] != "active" or existing["uid"] != b["uid"]:
                return False
            if name == "calendar.move":
                if b["slot"] in obj["unavailable"]:
                    return False
                new_booking(obj, b["slot"], self.f["replace_id"])
            else:
                existing["status"] = "cancelled"
        elif name in ("crm.sync", "reminder.sync"):
            obj["a"] = deepcopy(b["a"])
        elif name == "notification.send":
            obj["sent"].append({**b, "at": self.clock, "step": self.world["step"]})
        else:
            raise ValueError("unknown write")
        self.change(service)
        self.effect(effect, command=cmd, actor="worker", body=b)
        return True
