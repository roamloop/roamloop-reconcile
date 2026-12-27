"""All default commands run on the local simulator, with no model client."""

import argparse
import asyncio
import json

from roamloop_reconcile.contract import dumps

from .catalog import GROUPS, tasks
from .study import fit, report, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("tasks", "study", "scores", "openenv", "verifiers"))
    parser.add_argument("--split", choices=GROUPS, default="train")
    args = parser.parse_args()
    if args.command == "study":
        print(json.dumps(report(), sort_keys=True, indent=2))
        return
    if args.command == "scores":
        records = rows(args.split, fit())
    elif args.command == "tasks":
        records = (task.record() for task in tasks(args.split))
    elif args.command == "openenv":
        from .sdk import transitions

        records = transitions(args.split)
    else:
        from .sdk import verify_vf

        records = asyncio.run(verify_vf(args.split))
    for record in records:
        print(dumps(record))


if __name__ == "__main__":
    main()
