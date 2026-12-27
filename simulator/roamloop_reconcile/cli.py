"""Local-only CLI. stdin/stdout are UTF-8 JSON for automation, demo and bench are for people."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .api import Session
from .contract import POLICIES, dumps, loads, require
from .replay import cases, compare, example, replay

MAX_BYTES = 2**20


def _input(path):
    if path == "-":
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        with Path(path).open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES, "expected JSON smaller than one MiB")
    return loads(data.decode("utf8"))


def _case(source):
    return example(source) if source in cases() else _input(source)


def _print_table(data):
    header = ["case", *POLICIES]
    rows = [
        [case, *[v["verdict"] + "/" + str(v["cost"]["reads"]) for v in score.values()]]
        for case, score in data.items()
    ]
    widths = [max(map(len, col)) for col in zip(header, *rows)]
    print("Public scripts · outcome / service reads")
    for r in [header, *rows]:
        print("  ".join(word.ljust(w) for word, w in zip(r, widths)).rstrip())


def _demo(d):
    first = d["runs"]["reconcile"]
    print(f"RoamLoop  ·  {first['case']}  ·  offline")
    names = {
        "wms.cancel_requested": "stop request",
        "merchant.cancel_requested": "cancel order",
        "wms.shipped": "dispatch",
        "payment.submitted": "request refund",
        "notification.send": "send notice",
        "reminder.sync": "sync reminder",
        "calendar.move": "move booking",
        "calendar.cancel": "cancel booking",
        "crm.sync": "sync CRM",
    }
    grid = [["step", "t", "action", *POLICIES]]
    for i, row in enumerate(first["frames"]):
        a = row["action"]
        event = a["type"]
        if event == "intent":
            event = f"v{a['version']} {a['op']}"
        elif event == "checkpoint":
            event = "[" + a["name"] + "]"
        elif event == "webhook":
            event = "hook " + str(a.get("seq", "-"))
        elif event in ("external", "switch"):
            event += " " + str(a.get("op", a.get("client")))
        elif event == "fault":
            event = a["mode"]
        cells = []
        for run in d["runs"].values():
            frame = run["frames"][i]
            s = frame["snapshot"]
            writes = [e["effect"] for e in frame["effects"] if e["actor"] == "worker"]
            value = names.get(writes[0], writes[0]) if writes else s["status"]
            if any(issue["frame"] == i for issue in run["grade"]["issues"]):
                value = "! " + value
            cells.append(value)
        grid.append([str(i), str(row["snapshot"]["clock"]), event, *cells])
    widths = [max(map(len, col)) for col in zip(*grid)]
    for frame, clock, event, *values in grid:
        left = f"{frame:>{widths[0]}}  {clock:>{widths[1]}}  {event:<{widths[2]}}"
        print(
            left + "  " + " | ".join(word.ljust(w) for word, w in zip(values, widths[3:])).rstrip()
        )
    print("! = wrong effect or claim in this frame")
    for policy, run in d["runs"].items():
        g = run["grade"]
        cost = g["cost"]
        errors = sorted({i["code"] for i in g["issues"]})
        final = run["frames"][-1]["truth"]
        if "wms" in final:
            amount = sum(
                e["amount"] for e in final["payment"]["entries"] if e["status"] == "success"
            )
            facts = (
                f"warehouse {final['wms']['phase']}, order {final['merchant']['status']}, "
                f"refund {amount} minor units"
            )
        else:
            current = final["calendar"]["current"]
            a = final["calendar"]["chain"][current]
            facts = (
                f"{current} {a['status']}, CRM {final['crm']['a']['status']}, "
                f"reminder {'active' if final['reminder']['a'] else 'off'}"
            )
        print(
            f"{policy:<14} {g['verdict']:<12} reads {cost['reads']}, write attempts {cost['attempts']}"
        )
        print(f"  {facts}, notices {len(final['notification']['sent'])}")
        if errors:
            print("  " + ", ".join(errors))


def parser():
    p = argparse.ArgumentParser(
        prog="roamloop-reconcile",
        description="Simulated services only. No credentials or network.",
    )
    sub = p.add_subparsers(dest="verb", required=True)
    sub.add_parser("cases", help="list bundled scenarios")
    for verb in ("demo", "replay", "compare", "wire"):
        q = sub.add_parser(
            verb,
            help={
                "demo": "print a three-policy timeline",
                "replay": "emit one trace",
                "compare": "emit all traces",
                "wire": "emit order protocol examples",
            }[verb],
        )
        q.add_argument(
            "source", default="order", nargs="?", help="example name, JSON path or - for stdin"
        )
        if verb in ("replay", "wire"):
            q.add_argument("--policy", choices=POLICIES, default="reconcile")
    q = sub.add_parser("bench", help="grade all bundled examples")
    q.add_argument("--json", action="store_true")
    for verb in ("reset", "state", "step", "history", "audit"):
        q = sub.add_parser(verb)
        q.add_argument("--db", required=True, help="dedicated local sandbox database")
        q.add_argument("--name", default="demo")
        q.add_argument("--policy", choices=POLICIES, default="reconcile")
        q.add_argument("--client-id", default="cli")
        if verb == "reset":
            q.add_argument(
                "fixture", nargs="?", default="order", help="order, calendar or - for fixture JSON"
            )
        if verb == "step":
            q.add_argument(
                "action", nargs="?", default="-", help="inline JSON object or - for stdin"
            )
    return p


def execute(args):
    verb = args.verb
    if verb == "cases":
        print("\n".join(cases()))
    elif verb == "demo":
        _demo(compare(_case(args.source)))
    elif verb == "replay":
        return replay(_case(args.source), args.policy)
    elif verb == "compare":
        return compare(_case(args.source))
    elif verb == "wire":
        from .wire import sample

        return sample(replay(_case(args.source), args.policy))
    elif verb == "bench":
        summary = {
            case: {key: run["grade"] for key, run in compare(example(case))["runs"].items()}
            for case in cases()
        }
        if args.json:
            return summary
        _print_table(summary)
    else:
        with Session(args.db, args.name, args.policy, args.client_id) as s:
            if verb == "reset":
                return s.reset(_input("-") if args.fixture == "-" else args.fixture)
            if verb == "step":
                return s.step(_input("-") if args.action == "-" else loads(args.action))
            return {"state": s.state, "history": s.history, "audit": s.audit}[verb]()


def main() -> int:
    args = parser().parse_args()
    try:
        data = execute(args)
        if data is not None:
            print(dumps(data))
        return 0
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        print("Expected a UTF-8 JSON value.", file=sys.stderr)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("Could not read the input or access the sandbox database.", file=sys.stderr)
    return 2
