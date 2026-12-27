"""Export observations from a normalized input stream. Never loads a judge or executes input code."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import secrets
import sys

from roamloop_reconcile.contract import VERSION, dumps, loads, require
from roamloop_reconcile.replay import trace

PUBLIC_STATE = (
    "step_count",
    "clock",
    "revision",
    "last_client",
    "status",
    "reason",
    "owner",
    "goal",
    "done",
    "verified_at",
    "verified_step",
    "pending",
    "inflight",
)


def observed(case, method):
    data = trace(case, method)
    frames = []
    for row in data["frames"]:
        frames.append({**row, "snapshot": {k: row["snapshot"][k] for k in PUBLIC_STATE}})
    return {"checkpoints": data["checkpoints"], "frames": frames, "effects": data["effects"]}


def export(cases, assignment):
    require(isinstance(cases, list) and 1 <= len(cases) <= 64, "expected 1 to 64 scenarios")
    for serial, case in enumerate(cases, 1):
        require(isinstance(case, dict), "expected a scenario object")
        case_hash = hashlib.sha256(dumps(case).encode()).hexdigest()
        row = {"index": serial, "input_sha256": case_hash, "schema": VERSION}
        try:
            row["arms"] = {label: observed(case, method) for label, method in assignment.items()}
        except (ValueError, TypeError, RecursionError):
            # Retain the denominator and drop the whole pair. No input or error text is echoed.
            row["coverage"] = "unsupported"
        else:
            row["coverage"] = "paired"
        yield row


def assignment_file(path, batch, methods, *, read):
    if read:
        with path.open("rb") as held:
            raw = held.read(4097)
        require(len(raw) <= 4096, "invalid mapping")
        record = loads(raw.decode("utf8"))
        require(isinstance(record, dict) and record.get("batch_sha256") == batch, "wrong batch")
        labels = record.get("assignment")
        require(
            isinstance(labels, dict)
            and sorted(labels) == list("ABC"[: len(methods)])
            and sorted(labels.values()) == sorted(methods),
            "invalid methods",
        )
    else:
        secrets.SystemRandom().shuffle(methods)
        labels = dict(zip("ABC", methods))
        # Keep a random nonce with the private mapping. The public digest binds the run.
        record = {"batch_sha256": batch, "assignment": labels, "nonce": secrets.token_hex(16)}
        raw = (dumps(record) + "\n").encode("utf8")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as private:
            private.write(raw)
    return labels, hashlib.sha256(raw).hexdigest()


def paired_lines(items, labels, batch, commitment):
    for row in export(items, labels):
        line = dumps({"batch_sha256": batch, "assignment_sha256": commitment, **row})
        yield (line + "\n").encode("utf8"), int(row["coverage"] != "paired")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--assignment-out",
        type=Path,
        help="new private path for the A/B mapping, kept by the evaluation owner",
    )
    mode.add_argument(
        "--verify",
        nargs=2,
        metavar=("MAPPING", "PAIRS"),
        type=Path,
        help="read-only replay using a previously saved mapping and exact JSONL output",
    )
    parser.add_argument(
        "--include-fenced", action="store_true", help="also measure the third control"
    )
    args = parser.parse_args()
    try:
        body = sys.stdin.buffer.read(2**20 + 1)
        require(len(body) <= 2**20, "input too large")
        data = loads(body.decode("utf8"))
        items = data if isinstance(data, list) else [data]
        require(1 <= len(items) <= 64 and all(isinstance(x, dict) for x in items), "invalid cases")
        methods = ["native", "reconcile"]
        if args.include_fenced:
            methods.append("native_fenced")
        batch = hashlib.sha256(body).hexdigest()
        path = args.verify[0] if args.verify else args.assignment_out
        labels, digest = assignment_file(path, batch, methods, read=bool(args.verify))
        rows = paired_lines(items, labels, batch, digest)
        bad = 0
        if args.verify:
            with args.verify[1].open("rb") as saved:
                for line, unsupported in rows:
                    require(saved.read(len(line)) == line, "record mismatch")
                    bad += unsupported
                require(not saved.read(1), "extra records")
            print(f"{len(items)} record(s) reproduced exactly.", file=sys.stderr)
        else:
            for line, unsupported in rows:
                sys.stdout.buffer.write(line)
                bad += unsupported
    except (ValueError, OSError, RecursionError, TypeError):
        print(
            "Verification failed. Check the original input, mapping, cases and flags."
            if args.verify
            else "Use a new private assignment path and a UTF-8 scenario or array on stdin.",
            file=sys.stderr,
        )
        return 2
    if bad:
        print(f"{bad} unsupported input(s), retained in the batch.", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
