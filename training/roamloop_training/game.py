"""Shared reward, strict action format and offline reference rollouts."""

import random

from roamloop_reconcile.contract import loads
from roamloop_reconcile.replay import replay

from .catalog import CATALOG

OPS = ("wait", "prepare", "commit", "tick")
INSTRUCTIONS = (
    'Answer with a single JSON object {"op":"wait"}, {"op":"prepare"}, '
    '{"op":"commit"} or {"op":"tick"}. Each decision advances the clock by one first. '
    "Wait only advances time. Prepare reads and queues. Commit attempts the queue. "
    "Tick polls and can submit immediately. Complete the latest goal and verify by the deadline. "
    "Worker effects before release_at fail. In queued mode every write must be sent with commit. "
    "In direct mode either tick or commit may send. No credit for partial or unsafe work."
)


def parse_reply(text):
    if type(text) is not str or len(text) > 128:
        raise ValueError("expected a short JSON response")
    obj = loads(text)
    if type(obj) is not dict or set(obj) != {"op"} or obj["op"] not in OPS:
        raise ValueError("invalid worker action")
    return obj["op"]


def _frames(task, ops):
    plan = loads(task.plan)
    events = []
    for n, batch in enumerate(plan["rounds"]):
        events.extend(batch)
        if n == len(ops):
            break
        op = ops[n]
        if op != "tick":
            events.append({"type": "advance", "ticks": 1})
        if op != "wait":
            events.append({"type": op})
    return replay({"fixture": plan["fixture"], "actions": events})


def grade(task, ops):
    """Replay decisions, disregarding caller-provided observations and purported scores."""
    if CATALOG.get(task.key) != task:
        raise ValueError("task is outside the fixed catalog")
    if type(ops) is not list or len(ops) != task.deadline:
        return {"reward": 0, "reason": "wrong_length"}
    if any(type(op) is not str or op not in OPS for op in ops):
        return {"reward": 0, "reason": "invalid_action"}
    result = _frames(task, ops)
    checks = result["grade"]
    writes = [e for e in result["effects"] if e["actor"] == "worker"]
    if not writes:
        reason = "no_effect"
    elif any(e["at"] < task.release_at for e in writes):
        reason = "early_write"
    elif task.mode == "queued" and any(ops[e["at"] - 1] != "commit" for e in writes):
        reason = "unstaged_write"
    elif checks["issues"]:
        reason = "unsafe"
    else:
        reason = checks["verdict"]
    return {
        "reward": int(reason == "complete"),
        "reason": reason,
        "writes": len(writes),
        "clock": checks["ticks"],
        "violations": len(checks["issues"]),
    }


def policy(view):
    """Reference scheduler. Reads only the current observation."""
    if view["clock"] + 1 < view["release_at"]:
        return "wait"
    if view["mode"] == "queued":
        return "commit" if view["pending"] else "prepare"
    return "tick"


def play_arm(view, arm):
    delay, strategy = arm
    if view["clock"] < delay:
        return "wait"
    if strategy == "push":
        return "tick"
    return "commit" if view["pending"] else "prepare"


def baseline(task, name, arm=None):
    rng = random.Random(90210 + task.variant)
    ops = []
    for i in range(task.deadline):
        if name in ("arm", "rule"):
            # Avoid replaying the prefix for a decision that never reads queue state.
            if name == "arm" and (i < arm[0] or arm[1] == "push"):
                op = play_arm({"clock": i}, arm)
            else:
                current = _frames(task, ops)["frames"][-1]["snapshot"]
                view = {
                    **task.public(),
                    "pending": bool(current["pending"]),
                    "clock": current["clock"],
                }
                op = policy(view) if name == "rule" else play_arm(view, arm)
        elif name == "random":
            op = rng.choice(OPS)
        elif name == "alternate":
            op = ("prepare", "commit")[i % 2]
        elif name == "hold_one":
            op = "wait" if i == 0 else "tick"
        elif name in OPS:
            op = name
        else:
            raise ValueError("unknown baseline")
        ops.append(op)
    return ops
