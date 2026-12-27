"""Cut the child between two durable ledgers. Run only synthetic, bundled scenarios."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import csv
from hashlib import sha256
from io import StringIO
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from roamloop_reconcile.api import snapshot
from roamloop_reconcile.contract import POLICIES, dumps, fixture, loads, require
from roamloop_reconcile.engine import apply, commit, new_run, track_async
from roamloop_reconcile.grading import check
from roamloop_reconcile.providers import Providers
from .study import retry_grid, intent

ROOT = Path(__file__).resolve().parents[1]
OUTCOME = ROOT / "docs/split.csv"
CUTS = {"uncommitted": 63, "committed": 64}
TICK = {"type": "tick"}


def create(path, payload):
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE record(id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL)")
        db.execute("INSERT INTO record VALUES(1,?)", (dumps(payload),))
        db.commit()


def read(path):
    with closing(sqlite3.connect(path)) as db:
        return loads(db.execute("SELECT state FROM record WHERE id=1").fetchone()[0])


def cut_child(temp, mode):
    # All file names are chosen by the parent in a new private temporary directory.
    folder = Path(temp)
    controller, service = folder / "controller.sqlite", folder / "service.sqlite"
    data = read(controller)
    cfg, c = data["config"], data["control"]
    world = read(service)

    class Endpoint(Providers):
        def submit(self, cmd):
            require(super().submit(cmd) == "ack", "cut did not hit an accepted operation")
            with closing(sqlite3.connect(service)) as conn:
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("UPDATE record SET state=? WHERE id=1", (dumps(self.world),))
                if mode == "committed":
                    conn.commit()
                # Leave the transaction open for 'uncommitted'. No callback in either arm.
                os._exit(CUTS[mode])

    commit(c, Endpoint(cfg, world, c["metrics"]))
    raise AssertionError("no submit reached")


def cut(run, mode, *, remember):
    """Return pre-ack control and whatever the separate service actually committed."""
    require(mode in CUTS, "unknown cut")
    with TemporaryDirectory(prefix="roamloop-cut-") as temp:
        folder = Path(temp)
        controller, service = folder / "controller.sqlite", folder / "service.sqlite"
        c = run["control"]
        cmd = c["pending"]
        if remember:
            # A production adapter would persist this immediately before crossing the I/O boundary.
            track_async(c, cmd)
        planned = {"config": run["config"], "control": c}
        create(controller, planned)
        create(service, run["world"])
        require(not controller.samefile(service), "separate commits required")
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import sys; from experiments.split_commit import cut_child; cut_child(*sys.argv[1:])",
                temp,
                mode,
            ],
            capture_output=True,
            cwd=ROOT,
            timeout=25,
        )
        require(proc.returncode == CUTS[mode], "unexpected child exit")
        loaded = read(controller)
        require(loaded == planned, "controller learned an acknowledgement")
        # Only the simulator/evaluator reads the service file. A controller sees ordinary ports.
        world = read(service)
        prefix = run["world"]["effects"]
        added = world["effects"][len(prefix) :]
        require(world["effects"][: len(prefix)] == prefix, "lost earlier effects")
        if mode == "committed":
            require(
                len(added) == 1
                and added[0]["key"] == cmd["key"]
                and world["receipts"].get(cmd["key"]) == cmd["body"],
                "missing service effect",
            )
        else:
            require(world == run["world"], "uncommitted effect survived")
        return {**loaded, "world": world}


def designs():
    for case in retry_grid():
        target, mode, goal = case["case"].rsplit(".", 2)
        if mode != "crash_after":
            continue
        a = case["actions"]
        yield (
            case["fixture"],
            target,
            a[0],
            a[2]["repeat"],
            None if goal == "unchanged" else a[5],
        )


def run_one(design, policy, mode, *, remember=True):
    initial, target, goal, number, change = design
    run = new_run(fixture(initial), policy)
    saved = []

    def observe(action, who):
        before = len(saved[-1]["truth_effects"]) if saved else 0
        w = run["world"]
        state = snapshot("cut", "replay", len(saved), who, run)
        # Freeze evaluation frames before the next mutation.
        frame = {
            "action": action,
            "snapshot": state,
            "truth": w["services"],
            "truth_effects": w["effects"],
            "effects": w["effects"][before:],
        }
        saved.append(loads(dumps(frame)))

    def step(event, actor="first"):
        apply(run, event)
        observe(event, actor)

    observe({"type": "reset"}, "first")
    step(goal)
    for _ in range(number - 1):
        step(TICK)
    # Split the target tick into clock advance, durable prepare and a separate commit.
    step({"type": "advance", "ticks": 1})
    step({"type": "prepare"})
    pending = run["control"]["pending"]
    require(
        pending and pending["write"] == target and pending["due"] <= run["world"]["clock"],
        "unexpected target or timing",
    )
    key = pending["key"]
    run["world"]["step"] += 1
    run = cut(run, mode, remember=remember)
    observe({"type": "commit"}, "first")
    if change is not None:
        step(change, "second")
    for _ in range(10):
        step(TICK, "second")
    result = check(saved)
    actions = run["world"]["effects"]
    duplicate_count = sum(1 for e in actions if e.get("key") == key)
    require(duplicate_count <= 1, "repeated side effect")
    return {
        "target": target,
        "goal": "unchanged" if change is None else "replaced",
        "policy": policy,
        "cut": mode,
        "tracked": int(remember),
        "exit": CUTS[mode],
        "committed_at_exit": int(mode == "committed"),
        "writes_with_initial_key": duplicate_count,
        "verdict": result["verdict"],
        "reason": run["control"]["reason"],
        "issues": "+".join(sorted({p["code"] for p in result["issues"]})),
        "worker_effects": sum(e["actor"] == "worker" for e in actions),
        "receipts": len(run["world"]["receipts"]),
        "trace_sha256": sha256(dumps(saved).encode()).hexdigest(),
    }


def suspended_stop():
    return (
        {"kind": "order", "wms_reply": "hold"},
        "wms.cancel",
        intent(1, "cancel"),
        1,
        intent(2, "refund", refund_to=1200),
    )


def rows():
    for design in designs():
        for when in CUTS:
            for method in POLICIES:
                yield {"group": "grid", **run_one(design, method, when)}
    for when in CUTS:
        for use_marker in (False, True):
            yield {
                "group": "pending",
                **run_one(suspended_stop(), "reconcile", when, remember=use_marker),
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check", action="store_true", help="compare the full trial with saved rows"
    )
    mode.add_argument("--csv", action="store_true", help="stream new trial results to stdout")
    mode.add_argument(
        "--pending", action="store_true", help="compare four cuts around a pending stop"
    )
    args = parser.parse_args()
    if args.pending:
        for when in CUTS:
            for use_marker in (False, True):
                row = run_one(suspended_stop(), "reconcile", when, remember=use_marker)
                print(
                    when,
                    "tracked" if use_marker else "queue-only",
                    row["verdict"],
                    row["issues"] or row["reason"],
                )
        return
    sample = list(rows())
    require(len(sample) == 112, "incomplete run")
    buf = StringIO()
    w = csv.DictWriter(buf, fieldnames=list(sample[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(sample)
    body = buf.getvalue().encode()
    if args.csv:
        sys.stdout.buffer.write(body)
    else:
        require(body == OUTCOME.read_bytes(), "crash run changed")
        print("112 independent child exits reproduced. 108 grid rows, 4 pending-stop comparisons.")
        for method in POLICIES:
            counts = Counter(
                r["verdict"] for r in sample if r["group"] == "grid" and r["policy"] == method
            )
            print(method, dumps(dict(counts)))


if __name__ == "__main__":
    main()
