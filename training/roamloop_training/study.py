"""Offline contextual bandit. Learn a choice among eight fixed schedules using train only."""

from collections import Counter, defaultdict
from itertools import product
from hashlib import sha256

from roamloop_reconcile.contract import dumps

from .catalog import tasks
from .game import baseline, grade, play_arm

ARMS = tuple(product(range(4), ("push", "stage")))
POLICIES = ("wait", "tick", "hold_one", "alternate", "random", "learned", "rule")


def context(task):
    return f"{task.mode}/{task.release_at}"


def fit():
    # Each context has the same denominator across arms. Stable ties prefer shorter waits.
    wins = defaultdict(Counter)
    for task in tasks("train"):
        for arm in ARMS:
            ops = baseline(task, "arm", arm)
            wins[context(task)][arm] += grade(task, ops)["reward"]
    return {key: max(ARMS, key=counts.get) for key, counts in sorted(wins.items())}


def learned_action(view, table):
    key = f"{view['mode']}/{view['release_at']}"
    return play_arm(view, table[key])


def fingerprint(records):
    return sha256("".join(dumps(r) + "\n" for r in records).encode()).hexdigest()


def rows(split, table):
    for task in tasks(split):
        for name in POLICIES:
            if name == "learned":
                ops = baseline(task, "arm", table[context(task)])
            else:
                ops = baseline(task, name)
            yield {
                "id": task.key,
                "family": task.family,
                "split": split,
                "policy": name,
                "ops": ops,
                **grade(task, ops),
            }


def report():
    table = fit()
    result = {
        "schema": "roamloop.study.v1",
        "train_episodes": len(tasks("train")) * len(ARMS),
        "table": table,
    }
    for split in ("train", "eval"):
        data = list(rows(split, table))
        families = sorted({r["family"] for r in data})
        result[split] = {
            "tasks": len(tasks(split)),
            "catalog_sha256": fingerprint(t.record() for t in tasks(split)),
            "scores_sha256": fingerprint(data),
            "wins": {p: sum(r["reward"] for r in data if r["policy"] == p) for p in POLICIES},
            "by_family": {
                f: {
                    p: sum(r["reward"] for r in data if r["family"] == f and r["policy"] == p)
                    for p in POLICIES
                }
                for f in families
            },
        }
    return result
