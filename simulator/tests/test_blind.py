import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from experiments.blind import export
from roamloop_reconcile.replay import example


class BlindExport(unittest.TestCase):
    def test_no_scores_or_labels(self):
        labelled = example("order")
        labelled["case"] = "unexposed-id"
        rows = list(export([labelled], {"A": "native", "B": "reconcile"}))
        data = json.dumps(rows)
        for key in (
            '"grade"',
            '"verdict"',
            '"policy"',
            '"reward"',
            '"metrics"',
            '"activity"',
            '"native"',
            '"reconcile"',
            "unexposed-id",
        ):
            self.assertNotIn(key, data)
        self.assertTrue(rows[0]["arms"]["A"]["effects"])
        self.assertTrue(rows[0]["arms"]["B"]["frames"][-1]["snapshot"]["done"])

    def test_malformed_pair_preserved(self):
        rows = list(export([{}, example("calendar")], {"B": "native", "A": "reconcile"}))
        self.assertEqual([r["coverage"] for r in rows], ["unsupported", "paired"])
        self.assertNotIn("arms", rows[0])

    def test_held_mapping_and_no_overwrite(self):
        data = [example("order"), example("calendar"), {"fixture": "other", "actions": []}]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "key.json"

            def run():
                return subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "experiments.blind",
                        "--assignment-out",
                        str(path),
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    text=True,
                    capture_output=True,
                    input=json.dumps(data),
                    timeout=20,
                )

            first = run()
            self.assertEqual(first.returncode, 3, first.stderr)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            key = path.read_bytes()
            labels = json.loads(key)
            rows = [json.loads(s) for s in first.stdout.splitlines()]
            self.assertEqual(len(rows), 3)
            self.assertEqual({r["batch_sha256"] for r in rows}, {labels["batch_sha256"]})
            self.assertEqual(set(labels["assignment"].values()), {"native", "reconcile"})
            self.assertEqual(run().returncode, 2)
            self.assertEqual(path.read_bytes(), key)

    def test_bypasses_internal_grader(self):
        from unittest.mock import patch

        with patch("roamloop_reconcile.replay.check", side_effect=AssertionError):
            row = next(export([example("order")], {"A": "reconcile", "B": "native"}))
        self.assertEqual(row["coverage"], "paired")
        self.assertEqual(set(row["arms"]["A"]["checkpoints"]), {"before", "changed", "deadline"})

    def test_verify_reproduces_full_input_and_fails_on_mutation(self):
        import hashlib

        with TemporaryDirectory() as temp:
            base = Path(temp)
            key, data = base / "receipt", base / "pairs"
            payload = json.dumps([example("calendar"), example("last-inch")]).encode("utf8")

            def call(*args, body=payload):
                return subprocess.run(
                    [sys.executable, "-B", "-m", "experiments.blind", *args],
                    input=body,
                    capture_output=True,
                    cwd=Path(__file__).resolve().parents[1],
                    timeout=30,
                )

            create = call("--assignment-out", key, "--include-fenced")
            self.assertEqual(create.returncode, 0)
            data.write_bytes(create.stdout)
            rows = [json.loads(x) for x in create.stdout.splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(set(rows[0]["arms"]), set("ABC"))
            before = key.read_bytes()
            self.assertEqual(rows[1]["assignment_sha256"], hashlib.sha256(before).hexdigest())
            args = ("--verify", key, data, "--include-fenced")
            check = call(*args)
            self.assertEqual(check.returncode, 0)
            self.assertFalse(check.stdout)
            self.assertEqual(data.read_bytes(), create.stdout)
            self.assertEqual(call(*args, body=payload + b"\n").returncode, 2)
            self.assertEqual(call("--verify", key, data).returncode, 2)
            key.write_bytes(before + b" ")
            self.assertEqual(call(*args).returncode, 2)
            key.write_bytes(before)
            for changed in (
                b"",
                create.stdout[:-1],
                create.stdout + b"\n",
                b"".join(reversed(create.stdout.splitlines(keepends=True))),
            ):
                data.write_bytes(changed)
                self.assertEqual(call(*args).returncode, 2)
            self.assertEqual(key.read_bytes(), before)
