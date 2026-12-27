import json
import unittest
from pathlib import Path

from roamloop_evidence.__main__ import report
from roamloop_evidence.core import BUDGET, CATALOG, GROUPS, LINES, Episode, cases
from roamloop_evidence.policies import decision


class EvidenceTests(unittest.TestCase):
    def test_disjoint_mechanisms_and_indistinguishable_twins(self):
        self.assertEqual(len(CATALOG), 48)
        self.assertTrue(set(GROUPS["train"]).isdisjoint(GROUPS["eval"]))
        for split in GROUPS:
            rows = list(cases(split))
            self.assertEqual(len(rows), 24)
            for left, right in zip(rows[::2], rows[1::2], strict=True):
                a, b = Episode(left.key), Episode(right.key)
                self.assertEqual(a.view(), b.view())
                self.assertEqual(set(a.view()), {"manifest", "evidence", "remaining"})
                x, y = json.loads(left.sealed), json.loads(right.sealed)
                changes = [
                    (line, src, k)
                    for line in LINES
                    for src, doc in x["records"][line].items()
                    for k, v in doc.items()
                    if y["records"][line][src][k] != v
                ]
                self.assertEqual(len(changes), 1)
                line, src, _ = changes[0]
                read = {"op": "read", "line": line, "source": src}
                self.assertNotEqual(a.step(read), b.step(read))
                self.assertNotEqual(x["targets"][line]["label"], y["targets"][line]["label"])

    def test_correct_labels_need_witnesses_for_all_three_dispositions(self):
        covered = set()
        for case in CATALOG.values():
            targets = json.loads(case.sealed)["targets"]
            labels = {k: v["label"] for k, v in targets.items()}
            for line in LINES:
                game = Episode(case.key)
                for k, v in targets.items():
                    for source in v["need"]:
                        if k != line or source != v["need"][-1]:
                            game.step({"op": "read", "line": k, "source": source})
                game.step({"op": "submit", "verdicts": labels})
                self.assertEqual(game.reward, 0)
                covered.add(labels[line])
                with self.assertRaises(ValueError):
                    game.step({"op": "stop"})
        self.assertEqual(covered, {"clear", "review", "escalate"})

    def test_spoofed_view_and_repeated_reads_cannot_buy_extra_budget(self):
        game = Episode(next(cases("train")).key)
        read = {"op": "read", "line": "A", "source": "invoice"}
        with self.assertRaises(ValueError):
            game.step({**read, "score": 1})
        self.assertEqual(game.steps, 0)
        public = game.step(read)
        public["evidence"]["A"]["invoice"]["copies"] = 99
        public["remaining"] = 500
        self.assertNotEqual(game.view(), public)
        for _ in range(BUDGET - 1):
            game.step(read)
        self.assertEqual(game.view()["remaining"], 0)
        game.step({"op": "read", "line": "C", "source": "invoice"})
        self.assertTrue(game.done)
        self.assertEqual(game.reward, 0)
        self.assertFalse(game.view()["evidence"]["C"])

    def test_read_cost_and_baselines(self):
        data = report()
        expected = json.loads(
            (Path(__file__).resolve().parents[1] / "evidence-results.json").read_text()
        )
        self.assertEqual(data, expected)
        for scores in data.values():
            self.assertEqual(scores["always_stop"]["passed"], 0)
            self.assertEqual(scores["always_clear"]["passed"], 0)
            self.assertEqual(scores["routed"]["passed"], scores["adaptive"]["passed"])
            self.assertLess(scores["adaptive"]["reads"], scores["routed"]["reads"])
        for case in CATALOG.values():
            game = Episode(case.key)
            while not game.done:
                self.assertEqual(game.reward, 0)
                game.step(decision(game.view()))
            self.assertAlmostEqual(game.reward, 1 - 0.05 * game.reads)
