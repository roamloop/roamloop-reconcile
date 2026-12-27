"""Deterministic replay for public or privately graded cases. No evaluation callback runs in the worker."""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from tempfile import TemporaryDirectory

from .api import Session
from .contract import POLICIES, VERSION, code, fields, integer, loads, require
from .grading import check

MAX_STEPS = 512


def cases() -> list[str]:
    folder = resources.files("roamloop_reconcile").joinpath("cases")
    return sorted(item.name[:-5] for item in folder.iterdir() if item.name.endswith(".json"))


def example(name: str) -> dict:
    require(code(name) in cases(), "unknown public example")
    file = resources.files("roamloop_reconcile").joinpath("cases", name + ".json")
    return loads(file.read_text("utf8"))


def steps(items):
    require(isinstance(items, list), "actions must be a list")
    n = 0
    for event in items:
        require(isinstance(event, dict), "invalid action")
        count = 1
        if "repeat" in event:
            fields(event, ("type", "repeat"))
            require(event["type"] == "tick", "only bare ticks support repeat")
            count = integer(event["repeat"], 1, MAX_STEPS, "repeat")
            event = {"type": "tick"}
        n += count
        require(n <= MAX_STEPS, "too many actions")
        for _ in range(count):
            yield event


def trace(scenario: dict, policy: str = "reconcile") -> dict:
    """Run the policy without passing any frames to the built-in evaluator."""
    fields(scenario, ("fixture", "actions"), ("case", "schema"))
    require(scenario.get("schema", VERSION) == VERSION, "unsupported schema")
    name = code(scenario.get("case", "case"), "case")
    frames, checkpoints, effects = [], {}, []
    config = scenario["fixture"]
    actor = "desk1"

    def record(action):
        audit = session.audit()
        # The random database session id has no bearing on a portable trace.
        report = audit["snapshot"]
        report["episode_id"] = "replay"
        delta = audit["effects"][len(effects) :]
        effects.extend(delta)
        frames.append(
            {
                "index": len(frames),
                "client": actor,
                "action": action,
                "snapshot": report,
                "truth": audit["truth"],
                "effects": delta,
            }
        )

    with TemporaryDirectory(prefix="reconcile-") as folder:
        db = (
            Path(folder) / "replay.sqlite"
            if any(e.get("type") == "switch" for e in steps(scenario["actions"]))
            else ":memory:"
        )
        session = Session(db, "replay", policy, actor)
        try:
            initial = session.reset(config)
            record({"type": "reset"})
            for event in steps(scenario["actions"]):
                t = code(event.get("type"), "type")
                if t == "switch":
                    fields(event, ("type", "client"))
                    actor = code(event["client"], "client")
                    session.close()
                    session = Session(db, "replay", policy, actor)
                elif t == "checkpoint":
                    fields(event, ("type", "name"))
                    tag = code(event["name"], "checkpoint")
                    require(tag not in checkpoints, "duplicate checkpoint")
                    checkpoints[tag] = len(frames)
                else:
                    actual = dict(event)
                    if actual.get("episode_id") == "replay":
                        actual["episode_id"] = initial["episode_id"]
                    session.step(actual)
                record(event)
        finally:
            session.close()
    return {
        "schema": VERSION,
        "case": name,
        "policy": policy,
        "fixture": config,
        "checkpoints": checkpoints,
        "frames": frames,
        "effects": effects,
    }


def replay(scenario: dict, policy: str = "reconcile") -> dict:
    data = trace(scenario, policy)
    frames = data["frames"]
    data["windows"] = {k: check(frames[: idx + 1]) for k, idx in data["checkpoints"].items()}
    data["grade"] = check(frames)
    return data


def compare(scenario):
    return {"schema": VERSION, "runs": {policy: replay(scenario, policy) for policy in POLICIES}}
