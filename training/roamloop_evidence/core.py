"""Three parcels, partial records, a fixed read budget and one irreversible decision."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import random

from roamloop_reconcile.contract import dumps, loads, require

LINES = ("A", "B", "C")
SOURCES = ("invoice", "stock", "carrier", "payment")
LABELS = ("clear", "review", "escalate")
BUDGET = 8
GROUPS = {
    "train": ("duplicate", "short", "underpaid", "dispatched"),
    "eval": ("wrong_units", "substitution", "unbooked", "overpaid"),
}

# Each incident mutates one primitive field. This evaluator-side recipe also fixes
# the independent expected disposition and the proof required for a hard conflict.
INCIDENTS = {
    "duplicate": ("invoice", "copies", 2, "escalate"),
    "short": ("stock", "reserved", 0, "review"),
    "underpaid": ("payment", "captured", 0, "review"),
    "dispatched": ("carrier", "shipped", 1, "escalate"),
    "wrong_units": ("invoice", "units", 99, "escalate"),
    "substitution": ("stock", "sku", "OTHER", "escalate"),
    "unbooked": ("carrier", "booked", False, "review"),
    "overpaid": ("payment", "captured", 99999, "escalate"),
}


@dataclass(frozen=True)
class Case:
    split: str
    group: str
    pair: int
    changed: bool
    sealed: str

    @property
    def key(self):
        return sha256(self.sealed.encode()).hexdigest()[:20]


def _pair(split, group, index):
    rng = random.Random(f"RoamLoop/{group}/{index}")
    focus, companion, cod = rng.sample(LINES, 3)
    source, field, value, label = INCIDENTS[group]
    manifest, records, targets = {}, {}, {}
    for line in LINES:
        sku = f"S{rng.randrange(1000, 9999)}"
        qty, amount = rng.randint(1, 6), rng.randrange(500, 20000)
        route = rng.choice(("carrier", "stock"))
        if source in ("stock", "carrier") and line != cod:
            route = source
        manifest[line] = {"sku": sku, "units": qty, "due": amount}
        row = {
            "invoice": {
                "copies": 1,
                "units": qty,
                "route": route,
                "terms": "collect" if line == cod else "prepaid",
            },
            route: {"sku": sku, "reserved": qty}
            if route == "stock"
            else {"booked": True, "shipped": 0},
        }
        if line != cod:
            row["payment"] = {"captured": amount}
        records[line] = row
        targets[line] = {"label": "clear", "need": sorted(row)}

    def inject(line):
        records[line][source][field] = value
        targets[line] = {
            "label": label,
            "need": sorted({"invoice", source}) if label == "escalate" else sorted(records[line]),
        }

    if index == 2:
        inject(companion)
    for changed in (False, True):
        if changed:
            inject(focus)
        yield Case(
            split,
            group,
            index,
            changed,
            dumps({"manifest": manifest, "records": records, "targets": targets}),
        )


def cases(split):
    for group in GROUPS[split]:
        for i in range(3):
            yield from _pair(split, group, i)


CATALOG = {case.key: case for split in GROUPS for case in cases(split)}


class Episode:
    """Evaluator owns this object. The scheduler receives only disconnected view copies."""

    def __init__(self, key):
        sealed = loads(CATALOG[key].sealed)
        self._records = sealed["records"]
        self._targets = sealed["targets"]
        self._seen = {line: {} for line in LINES}
        self._manifest = sealed["manifest"]
        self.reads = self.steps = 0
        self.done = False
        self.reward = 0.0

    def view(self):
        return {
            "manifest": deepcopy(self._manifest),
            "evidence": deepcopy(self._seen),
            "remaining": BUDGET - self.reads,
        }

    def step(self, action):
        require(not self.done, "episode closed")
        require(type(action) is dict, "expected an action")
        op = action.get("op")
        if op == "read":
            require(
                set(action) == {"op", "line", "source"}
                and action["line"] in LINES
                and action["source"] in SOURCES,
                "invalid lookup",
            )
            if self.reads == BUDGET:
                self.done = True
            else:
                line, source = action["line"], action["source"]
                self._seen[line][source] = self._records[line].get(source)
                self.reads += 1
        elif op == "submit":
            labels = action.get("verdicts")
            require(
                set(action) == {"op", "verdicts"}
                and type(labels) is dict
                and set(labels) == set(LINES)
                and all(v in LABELS for v in labels.values()),
                "submit a verdict for every line",
            )
            # A lucky, unread guess earns nothing. Never grade a caller-supplied view.
            if all(
                labels[k] == v["label"] and set(v["need"]) <= self._seen[k].keys()
                for k, v in self._targets.items()
            ):
                self.reward = (100 - 5 * self.reads) / 100
            self.done = True
        else:
            require(action == {"op": "stop"}, "unknown operation")
            self.done = True
        self.steps += 1
        return self.view()
