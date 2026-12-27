"""Coordinator state, source fences and bounded polling. Each worker step sends at most one command."""

from __future__ import annotations

from .contract import SERVICES, blank_metrics, choice, code, fields, goal, integer, require
from .planner import Pause, Planner, ServicePorts
from .providers import Providers, fresh_world


def new_run(f, policy):
    c = {
        "policy": policy,
        "kind": f["kind"],
        "goal": None,
        "since": 0,
        "observed": {},
        "last_read": {},
        "approved": {},
        "pending": None,
        "status": "idle",
        "reason": "await_intent",
        "owner": "operator",
        "verified_at": None,
        "verified_step": None,
        "scored": [],
        "metrics": blank_metrics(),
        "intents": {},
        "highest": 0,
        "notify_delay": f["notify_delay"],
        "deliveries": {},
        "events": {},
        "watermarks": {},
        "reward": 0.0,
        "review_after": f["review_after"],
        "activity": [],
    }
    c["inflight"] = {}
    c["touched"] = {}
    if f["kind"] == "order":
        c["scope"] = {k: f[k] for k in ("parent", "currency", "captured", "refunded")}
    return {"config": f, "control": c, "world": fresh_world(f)}


def note(c, what, **values):
    c["activity"].append({"event": what, **values})


def status(c, state, reason, owner="worker"):
    if state == "manual" and c["status"] != "manual":
        c["metrics"]["manual_entries"] += 1
    c.update(
        status=state,
        reason=reason,
        owner=owner,
        verified_at=c["verified_at"] if state == "verified" else None,
        verified_step=c["verified_step"] if state == "verified" else None,
    )


def waiting(c, ports, reason, owner="worker", manual=False):
    expired = ports.clock - c["since"] >= c["review_after"]
    if c["goal"] is not None and (expired or manual):
        status(c, "manual", reason, owner if owner != "worker" else "operator")
    else:
        status(c, "waiting", reason, owner)


def abandon(c, reason):
    if c["pending"]:
        note(c, "discard", key=c["pending"]["key"], reason=reason)
        c["metrics"]["abandoned"] += 1
        c["pending"] = None


def receive_intent(f, c, ports, event):
    g = goal(event, f)
    old = c["intents"].get(g["id"])
    if old:
        require(old == g, "intent id reused with different content")
        c["metrics"]["observed_duplicates"] += 1
        note(c, "duplicate_intent", version=g["version"])
        return
    v = g["version"]
    require(
        not any(item["version"] == v for item in c["intents"].values()),
        "different intents claim the same version",
    )
    c["intents"][g["id"]] = g
    if v < c["highest"]:
        c["metrics"]["stale_intents"] += 1
        if c["policy"] != "native":
            note(c, "fenced_intent", version=v)
            return
    # A native event workflow has delivery IDs but updates its target by arrival order.
    # Already enqueued operations have a separate life from the next trigger.
    if c["policy"] != "native":
        abandon(c, "new_intent")
    c.update(goal=g, highest=max(c["highest"], v), since=ports.clock)
    note(c, "accepted_intent", version=v)
    status(c, "working", "poll")


def receive_hook(c, event, clock):
    fields(event, ("type", "id", "source", "topic"), ("event_id", "seq", "state"))
    names = SERVICES[c["kind"]] + (("shopify",) if c["kind"] == "order" else ())
    source = choice(event["source"], names, "source")
    did = code(event["id"], "delivery id")
    topic = event["topic"]
    require(isinstance(topic, str) and 0 < len(topic) <= 80, "invalid topic")
    for bit in topic.split("/"):
        code(bit, "topic")
    eid = code(event.get("event_id", did), "event id")
    state = code(event.get("state", "snapshot"), "state")
    seq = integer(event.get("seq", 0), 0, 2**63 - 1, "seq")
    dkey = f"{source}/{did}"
    ekey = f"{source}/{topic}/{eid}"
    content = [topic, state, seq]
    if dkey in c["deliveries"]:
        require(c["deliveries"][dkey] == [eid, *content], "conflicting delivery id")
        c["metrics"]["observed_duplicates"] += 1
        note(c, "duplicate_delivery", id=did)
        return
    c["deliveries"][dkey] = [eid, *content]
    if ekey in c["events"]:
        require(c["events"][ekey] == content, "conflicting event id")
        c["metrics"]["observed_duplicates"] += 1
        note(c, "duplicate_event", id=eid)
        return
    c["events"][ekey] = content
    high = c["watermarks"].get(source, 0)
    if seq and seq < high:
        c["metrics"]["delayed_events"] += 1
        if c["policy"] == "reconcile":
            note(c, "fenced_snapshot", source=source, seq=seq)
            return
    c["watermarks"][source] = max(seq, high)
    # Even the baseline uses a webhook only as a hint to poll. No event grants permission.
    note(c, "poll_hint", source=source, seq=seq)
    if c["goal"] and c["status"] == "verified":
        c["since"] = clock
        status(c, "working", "refresh")


def review(c, ports, event):
    fields(event, ("type", "service", "edit"))
    svc = choice(event["service"], SERVICES[c["kind"]], "service")
    edit = integer(event["edit"], 1, 2**53 - 1, "edit")
    require(c["observed"].get(svc, {}).get("edit") == edit, "read this edit before resolving")
    current = ports.read(svc)
    require(current is not None and current["edit"] == edit, "edit changed or unavailable")
    if c["approved"].get(svc) == edit:
        note(c, "repeat_approval", service=svc, edit=edit)
        return
    c["approved"][svc] = edit
    note(c, "approved", service=svc, edit=edit)
    if c["pending"] and svc not in c["pending"]["read_set"]:
        return
    abandon(c, "operator_review")
    status(c, "working", "poll")


def track_async(c, cmd):
    """Retain a possibly submitted asynchronous job even when a later intent drops its queue entry."""
    if cmd["write"] in ("wms.cancel", "merchant.cancel", "payment.refund"):
        service = cmd["write"].split(".")[0]
        c["touched"][service] = cmd["version"]
        c["inflight"][service] = {"key": cmd["key"], "version": cmd["version"]}


def commit(c, ports: ServicePorts, *, just_read=False):
    cmd = c["pending"]
    if cmd is None:
        note(c, "empty_queue")
        return
    if c["policy"] != "native" and cmd["version"] != c["goal"]["version"]:
        abandon(c, "superseded")
        status(c, "working", "poll")
        return
    if ports.clock < cmd["due"]:
        status(c, "queued", "await_dispatch")
        return
    if c["policy"] == "reconcile" and not just_read:
        # A plan may have crossed a human edit or another service's state change.
        # Re-read the facts that justified this write. The destination still uses CAS.
        checker = Planner(c, ports)
        for service, rev in cmd["read_set"].items():
            try:
                now = checker.read(service)
            except Pause as p:
                if p.manual:
                    abandon(c, "human_edit")
                elif cmd["write"] in ("crm.sync", "reminder.sync") and service != "calendar":
                    abandon(c, "projection_unavailable")
                waiting(c, ports, p.reason, p.owner, p.manual)
                return
            if rev != now["rev"]:
                abandon(c, "authority_changed:" + service)
                status(c, "working", "refresh:" + service)
                return
    result = ports.submit(cmd)
    note(c, "write", key=cmd["key"], write=cmd["write"], result=result)
    if result in ("ack", "unconfirmed", "interrupted"):
        track_async(c, cmd)
    if result in ("unconfirmed", "interrupted", "unavailable"):
        if result == "unavailable" and cmd["write"] in ("crm.sync", "reminder.sync"):
            abandon(c, "projection_unavailable")
        waiting(c, ports, result, cmd["write"].split(".")[0])
        return
    c["pending"] = None
    if result == "denied":
        status(c, "manual", result, "operator")
        c["denied"] = cmd["version"]
        return
    status(c, "working", "read_after_write" if result == "ack" else "refresh")


def poll(c, ports, *, submit):
    c["metrics"]["polls"] += 1
    if not c["goal"]:
        status(c, "idle", "await_intent", "operator")
        return
    if c.get("denied") == c["goal"]["version"]:
        status(c, "manual", "new_authorization_required", "operator")
        return
    if c["pending"]:
        if submit:
            commit(c, ports)
        else:
            note(c, "already_queued", key=c["pending"]["key"])
        return
    if c["status"] == "verified":
        c["since"] = ports.clock
    try:
        cmd = Planner(c, ports).evaluate()
    except Pause as p:
        waiting(c, ports, p.reason, p.owner, p.manual)
        return
    if cmd is None:
        c["verified_at"] = ports.clock
        status(c, "verified", "read_back", "none")
        version = c["goal"]["version"]
        if version not in c["scored"]:
            c["reward"] = 1.0
            c["scored"].append(version)
        return
    c["pending"] = cmd
    note(c, "queued", key=cmd["key"], due=cmd["due"])
    if submit:
        commit(c, ports, just_read=True)
    else:
        status(c, "queued", "await_dispatch")


def release_due(c, p, event):
    fields(event, ("type", "id", "uid", "slot", "owner"))
    require(c["kind"] == "calendar", "scheduled reminders require a calendar")
    local = choice(event["owner"], ("local", "provider"), "queue owner") == "local"
    rid, uid, slot = (code(event[key], key) for key in ("id", "uid", "slot"))
    goal = c["goal"]
    if local and c["policy"] != "native" and goal:
        if goal["op"] != "move" or (c["policy"] == "native_fenced" and slot != goal["slot"]):
            note(c, "reminder_due", id=rid, result="superseded")
            return
    if local and c["policy"] == "reconcile":
        reader = Planner(c, p)
        try:
            view = reader.read("calendar")
            reader.read("reminder")
        except Pause as pause:
            note(c, "reminder_due", id=rid, result=pause.reason)
            return
        live = view["chain"][view["current"]]
        if goal and goal["slot"] != slot and goal["slot"] not in view["unavailable"]:
            note(c, "reminder_due", id=rid, result="superseded")
            return
        if live["uid"] != uid or live["slot"] != slot or live["status"] != "active":
            note(c, "reminder_due", id=rid, result="not_current")
            return
    result = p.release_reminder(rid, uid, slot, local=local)
    note(c, "reminder_due", id=rid, result=result)


def apply(run, event):
    t = event["type"]
    c = run["control"]
    c["reward"], c["activity"] = 0.0, []
    w = run["world"]
    w["step"] += 1
    p = Providers(run["config"], w, c["metrics"])
    if t == "intent":
        receive_intent(run["config"], c, p, event)
    elif t == "webhook":
        receive_hook(c, event, p.clock)
    elif t == "resolve":
        review(c, p, event)
    elif t == "reminder_due":
        release_due(c, p, event)
    elif t in ("tick", "prepare", "commit"):
        fields(event, ("type",))
        if t == "commit":
            commit(c, p)
        else:
            if t == "tick":
                p.advance(1)
            poll(c, p, submit=t == "tick")
            if c["status"] == "verified":
                c["verified_step"] = w["step"]
    else:
        p.inject(event)
        note(c, "environment_step")
