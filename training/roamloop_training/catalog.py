"""Frozen, synthetic evaluator inputs. No imports from production connectors or user files."""

from dataclasses import asdict, dataclass
from hashlib import sha256

from roamloop_reconcile.contract import dumps, loads

GROUPS = {
    "train": ("release", "refund_revision", "booking_move", "stop_order"),
    "eval": ("withdraw_dispatch", "rebook", "stop_and_refund", "withdraw_booking"),
}


@dataclass(frozen=True)
class Task:
    split: str
    family: str
    variant: int
    release_at: int
    mode: str
    deadline: int
    plan: str

    @property
    def key(self):
        return sha256(dumps(asdict(self)).encode()).hexdigest()[:20]

    def record(self):
        return {
            "schema": "roamloop.training.v1",
            "id": self.key,
            **asdict(self),
            "plan": loads(self.plan),
        }

    def public(self):
        return {"release_at": self.release_at, "mode": self.mode, "deadline": self.deadline}


def _intent(op, version=1, **values):
    return {"type": "intent", "op": op, "version": version, "id": f"i-{version}", **values}


def _make(split, family, i):
    # Two submission rules crossed with three release times. A deadline covers
    # the writes, a final readback and any required notification or retry.
    queued = i >= 3
    delay = i % 3
    release = 1 + delay
    fixture = {"kind": "order"}
    first, revision, faults = [], [], []
    if family == "release":
        first = [_intent("ship", notify=False)]
        writes, slack = 1, 0
    elif family == "refund_revision":
        release += 1
        first = [_intent("refund", refund_to=8000)]
        revision = [_intent("refund", 2, refund_to=2000 + 500 * delay)]
        writes, slack = 2, 1
    elif family == "booking_move":
        fixture = {"kind": "calendar", "replace_id": delay != 1}
        first = [_intent("move", slot=("Fri", "Sun", "Wed")[delay])]
        writes, slack = 4, 1
    elif family == "stop_order":
        fixture["wms_delay"] = 1 + delay
        first = [_intent("cancel", notify=False)]
        writes, slack = 2, delay
    elif family == "withdraw_dispatch":
        release += 1
        first = [_intent("ship", notify=False)]
        revision = [{"type": "switch", "client": "support"}, _intent("cancel", 2)]
        faults = [{"type": "fault", "target": "wms.cancel", "mode": "lost_ack"}]
        writes, slack = 3, 2
    elif family == "rebook":
        release += 1
        fixture = {"kind": "calendar"}
        first = [_intent("move", slot="Thu")]
        revision = [_intent("move", 2, slot=("Sun", "Mon", "Fri")[delay])]
        faults = [{"type": "availability", "service": "crm", "up": False}]
        writes, slack = 4, 2
    elif family == "stop_and_refund":
        fixture["payment_delay"] = 2
        first = [_intent("cancel", refund_to=6500 + 100 * delay)]
        faults = [{"type": "fault", "target": "payment.refund", "mode": "crash_after"}]
        writes, slack = 4, 3
    elif family == "withdraw_booking":
        release += 1
        fixture = {"kind": "calendar"}
        first = [_intent("move", slot="Mon", notify=False)]
        revision = [
            _intent("cancel", 2),
            {"type": "reminder_due", "owner": "local", "id": "prior", "uid": "A", "slot": "Tue"},
        ]
        writes, slack = 4, 1
    else:
        raise ValueError("unknown task family")
    deadline = release + writes * (2 if queued else 1) + slack
    rounds = [[] for _ in range(deadline)]
    rounds[0].extend(first + faults)
    rounds[release - 1].extend(revision)
    if family == "rebook":
        rounds[release + 1].append({"type": "availability", "service": "crm", "up": True})
    if family == "stop_and_refund":
        rounds[release + 2].append({"type": "external", "op": "rotate"})
    return Task(
        split,
        family,
        i,
        release,
        "queued" if queued else "direct",
        deadline,
        dumps({"fixture": fixture, "rounds": rounds}),
    )


def tasks(split):
    if split not in GROUPS:
        raise ValueError("choose train or eval")
    return tuple(_make(split, family, i) for family in GROUPS[split] for i in range(6))


CATALOG = {t.key: t for split in GROUPS for t in tasks(split)}


def load_record(line, split):
    """Accept only exact catalog rows in the expected partition."""
    row = loads(line)
    task = CATALOG.get(row.get("id")) if isinstance(row, dict) else None
    if task is None or task.split != split or dumps(row) != dumps(task.record()):
        raise ValueError("unrecognized, changed or cross-split row")
    return task
