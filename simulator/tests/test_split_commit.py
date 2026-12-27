"""Exercise real OS exits across separate local files, only on temporary synthetic data."""

import csv
import unittest
from collections import Counter

from experiments.split_commit import CUTS, OUTCOME, designs, run_one, suspended_stop


class SplitCommit(unittest.TestCase):
    def test_pending_stop_is_not_forgotten_after_external_commit(self):
        lost = run_one(suspended_stop(), "reconcile", "committed", remember=False)
        tracked = run_one(suspended_stop(), "reconcile", "committed")
        self.assertEqual(lost["verdict"], "violated")
        self.assertEqual(lost["issues"], "incorrect_notice+premature_claim")
        self.assertEqual(lost["worker_effects"], 3)
        self.assertEqual(tracked["verdict"], "manual")
        self.assertEqual(tracked["reason"], "await_prior_stop")
        self.assertEqual(tracked["worker_effects"], 1)
        self.assertEqual(tracked["issues"], "")

    def test_restart_does_not_assume_a_commit(self):
        for remember in (False, True):
            row = run_one(suspended_stop(), "reconcile", "uncommitted", remember=remember)
            self.assertEqual(row["verdict"], "complete")
            self.assertEqual(row["writes_with_initial_key"], 0)
            self.assertEqual(row["worker_effects"], 2)

    def test_published_ledger_restarts_once_across_both_cuts(self):
        d = next(row for row in designs() if row[1] == "payment.refund" and row[4] is None)
        for when, exit_code in CUTS.items():
            row = run_one(d, "reconcile", when)
            self.assertEqual(row["exit"], exit_code)
            self.assertEqual(row["writes_with_initial_key"], 1)
            self.assertEqual(row["verdict"], "complete")
            self.assertEqual(row["worker_effects"], 2)
            self.assertEqual(row["receipts"], 2)

    def test_grid_shape_and_effect_totals(self):
        with OUTCOME.open() as stream:
            all_rows = list(csv.DictReader(stream))
        self.assertEqual(len(all_rows), 112)
        grid = [r for r in all_rows if r["group"] == "grid"]
        self.assertEqual(len(grid), 108)
        self.assertEqual(
            len({tuple(r[k] for k in ("target", "policy", "cut", "goal")) for r in grid}), 108
        )
        self.assertTrue(
            all(
                int(r["writes_with_initial_key"]) <= 1 and r["worker_effects"] == r["receipts"]
                for r in grid
            )
        )
        self.assertEqual(set(r["target"] for r in grid), {x[1] for x in designs()})
        for p in ("native", "native_fenced", "reconcile"):
            for when in CUTS:
                rows = [r for r in grid if r["policy"] == p and r["cut"] == when]
                self.assertEqual(
                    Counter(r["verdict"] for r in rows if r["goal"] == "unchanged"),
                    {"complete": 9},
                )
                expected = (
                    {"complete": 6, "manual": 3}
                    if when == "committed"
                    else ({"violated": 9} if p == "native" else {"complete": 9})
                )
                self.assertEqual(
                    Counter(r["verdict"] for r in rows if r["goal"] == "replaced"), expected
                )
