"""Recompute public contrasts and the timing grid. Never accept an external grader or arbitrary code."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
from pathlib import Path
import io

from roamloop_reconcile.contract import POLICIES, dumps
from roamloop_reconcile.replay import cases, compare, example

ROOT = Path(__file__).resolve().parents[1]
TICK = {"type": "tick"}
PREP = {"type": "prepare"}
COMMIT = {"type": "commit"}
CANCEL = {"type": "external", "op": "merchant_cancel"}
STOP = {"type": "external", "op": "stop"}


def intent(version, op, **kw):
    return {"type": "intent", "op": op, "version": version, "id": f"r{version}", **kw}


def cutoff():
    """Only the cancellation authority and the moment of cancellation vary."""
    for authority in ("store", "warehouse_first"):
        local = authority == "warehouse_first"
        before = [STOP, CANCEL] if local else [CANCEL]
        fault = {
            "type": "fault",
            "target": "wms.ship",
            "mode": "wms_stop_after_read" if local else "merchant_cancel_after_read",
        }
        for key, events in (
            ("no_change", [PREP, COMMIT]),
            ("before_prepare", [*before, PREP, COMMIT]),
            ("between_calls", [PREP, *before, COMMIT]),
            ("after_final_read", [PREP, fault, COMMIT]),
            # If the shipment has already left, the warehouse cannot acknowledge a stop.
            ("after_release", [PREP, COMMIT, STOP if local else CANCEL]),
        ):
            yield {
                "case": authority + "." + key,
                "fixture": "order",
                "actions": [intent(1, "ship"), *events, {"type": "tick", "repeat": 4}],
            }


def retry_grid():
    """Full 9 destinations × 3 outcomes × 2 subsequent goals. Hit each injected fault before switch."""
    cancel = intent(1, "cancel")
    withdraw = intent(2, "cancel", notify=False)
    move = intent(1, "move", slot="Thu")
    credit = intent(1, "refund", refund_to=800)
    targets = [
        ("wms.ship", 1, intent(1, "ship"), withdraw),
        ("wms.cancel", 1, cancel, withdraw),
        ("merchant.cancel", 2, cancel, withdraw),
        ("payment.refund", 1, credit, intent(2, "refund", refund_to=400)),
        ("notification.send", 3, credit, intent(2, "refund", refund_to=800, notify=False)),
        ("calendar.move", 1, move, withdraw),
        ("calendar.cancel", 1, cancel, intent(2, "move", slot="Thu")),
        ("crm.sync", 2, move, withdraw),
        ("reminder.sync", 3, move, withdraw),
    ]
    for target, when, first, change in targets:
        cal = target.split(".")[0] in ("calendar", "crm", "reminder")
        for mode in ("drop", "lost_ack", "crash_after"):
            for future in ("unchanged", "replaced"):
                steps = [
                    first,
                    {"type": "fault", "target": target, "mode": mode},
                    {"type": "tick", "repeat": when},
                    {"type": "checkpoint", "name": "fault"},
                    {"type": "switch", "client": "desk2"},
                ]
                if future == "replaced":
                    steps.append(change)
                steps.extend(
                    [{"type": "tick", "repeat": 10}, {"type": "checkpoint", "name": "deadline"}]
                )
                yield {
                    "fixture": "calendar" if cal else "order",
                    "case": f"{target}.{mode}.{future}",
                    "actions": steps,
                }


def rows():
    groups = {
        "public": (example(case) for case in cases()),
        "cutoff": cutoff(),
        "retries": retry_grid(),
    }
    for group, items in groups.items():
        for data in items:
            runs = compare(data)["runs"]
            for method in POLICIES:
                run = runs[method]
                grade = run["grade"]
                effects = run["effects"]
                assertion = "none"
                if group == "retries":
                    index = run["checkpoints"]["fault"]
                    writes = run["frames"][index]["snapshot"]["activity"]
                    mode = data["case"].split(".")[-2]
                    expect = "interrupted" if mode == "crash_after" else "unconfirmed"
                    if (
                        not writes
                        or writes[-1].get("result") != expect
                        or writes[-1].get("write") != data["case"].rsplit(".", 2)[0]
                    ):
                        raise ValueError("fault placement changed")
                    assertion = "reached"
                count = Counter(e["effect"] for e in effects)
                cost = grade["cost"]
                yield {
                    "group": group,
                    "case": data["case"],
                    "policy": method,
                    "verdict": grade["verdict"],
                    "issues": "|".join(sorted({i["code"] for i in grade["issues"]})),
                    "fault": assertion,
                    "reads": cost["reads"],
                    "attempts": cost["attempts"],
                    "writes": cost["accepted"],
                    "dispatched": count["wms.shipped"],
                    "notices": count["notification.send"],
                    "refunds": count["payment.submitted"],
                    "amount_submitted": sum(
                        x["body"]["amount"] for x in effects if x["effect"] == "payment.submitted"
                    ),
                    "first_readback": grade["first_verified_frame"],
                    "trace_sha256": hashlib.sha256(dumps(run).encode("utf8")).hexdigest(),
                }


def table(data):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(data[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    return out.getvalue()


def summary(data):
    for part in ("public", "cutoff", "unchanged", "replaced"):
        for method in POLICIES:
            selected = [
                r
                for r in data
                if r["policy"] == method and (r["group"] == part or r["case"].endswith("." + part))
            ]
            counts = Counter(r["verdict"] for r in selected)
            print(
                part.ljust(10),
                method.ljust(15),
                *[
                    f"{key}={counts[key]}"
                    for key in ("complete", "manual", "unconfirmed", "violated")
                ],
                f"reads={sum(r['reads'] for r in selected)}",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--csv", action="store_true", help="print all rows, without writing to the source"
    )
    parser.add_argument(
        "--check", action="store_true", help="compare with the frozen offline table"
    )
    parser.add_argument("--emit-case", help="print the input JSON for one cutoff or retry case")
    args = parser.parse_args()
    if args.emit_case:
        for case in (*cutoff(), *retry_grid()):
            if case["case"] == args.emit_case:
                print(dumps(case))
                return
        parser.error("case not in generated contrasts")
    data = list(rows())
    if args.check:
        if table(data).encode("utf8") != (ROOT / "docs" / "outcomes.csv").read_bytes():
            raise SystemExit(
                "Mismatch. Inspect the regenerated rows before replacing any evidence."
            )
    if args.csv:
        print(table(data), end="")
    else:
        summary(data)


if __name__ == "__main__":
    main()
