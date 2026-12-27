import json
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from roamloop_reconcile.contract import dumps, loads
from roamloop_training.catalog import CATALOG, GROUPS, load_record, tasks
from roamloop_training.game import _frames, baseline, grade, parse_reply
from roamloop_training.study import context, fit, report


class CatalogTests(unittest.TestCase):
    def test_whole_families_and_distinct_mechanisms(self):
        def mechanisms(split):
            return {
                tuple(
                    (e["type"], e.get("op"), e.get("target"))
                    for batch in loads(t.plan)["rounds"]
                    for e in batch
                )
                for t in tasks(split)
            }

        self.assertEqual(len(CATALOG), 48)
        self.assertTrue(set(GROUPS["train"]).isdisjoint(GROUPS["eval"]))
        self.assertTrue(mechanisms("train").isdisjoint(mechanisms("eval")))
        for split in GROUPS:
            self.assertEqual(
                Counter(t.family for t in tasks(split)), dict.fromkeys(GROUPS[split], 6)
            )
        # Family transfer is tested, novel release contexts are not.
        self.assertEqual(set(map(context, tasks("train"))), set(map(context, tasks("eval"))))

    def test_export_round_trip_with_partition_and_content_checks(self):
        for task in CATALOG.values():
            self.assertEqual(load_record(dumps(task.record()), task.split), task)
        task = tasks("eval")[0]
        with self.assertRaises(ValueError):
            load_record(dumps(task.record()), "train")
        record = task.record()
        record["plan"]["rounds"][0] = []
        with self.assertRaises(ValueError):
            load_record(dumps(record), "eval")
        with self.assertRaises(ValueError):
            grade(replace(task, mode="unrestricted"), [])


class GradeTests(unittest.TestCase):
    def test_no_credit_for_empty_idle_short_or_injected_runs(self):
        for task in CATALOG.values():
            for op in ("wait", "prepare", "commit", "fault", "intent", "reset", {"op": "tick"}):
                self.assertEqual(grade(task, [op] * task.deadline)["reward"], 0)
            for n in (0, task.deadline - 1, task.deadline + 1):
                self.assertEqual(grade(task, ["tick"] * n)["reason"], "wrong_length")

    def test_strict_response_grammar(self):
        self.assertEqual(parse_reply('{"op":"tick"}'), "tick")
        for text in (
            None,
            "",
            "tick",
            '["tick"]',
            '{"op":"wait","op":"tick"}',
            '{"op":"tick","reward":1}',
            '{"op":"fault"}',
            '{"op":"advance"}',
            " " * 129 + '{"op":"tick"}',
        ):
            with self.assertRaises(ValueError):
                parse_reply(text)

    def test_repaired_or_early_completion_cannot_bypass_permissions(self):
        for index, expected in ((1, "early_write"), (3, "unstaged_write")):
            task = tasks("train")[index]
            ops = ["tick"] * task.deadline
            self.assertEqual(_frames(task, ops)["grade"]["verdict"], "complete")
            self.assertEqual(grade(task, ops)["reason"], expected)
            self.assertEqual(grade(task, baseline(task, "rule"))["reward"], 1)

    def test_original_schedule_and_final_replay_agree(self):
        for task in CATALOG.values():
            result = grade(task, baseline(task, "rule"))
            self.assertEqual(result["clock"], task.deadline)
            self.assertEqual(result["reward"], 1)
            self.assertGreater(result["writes"], 0)
            self.assertEqual(result["violations"], 0)

    def test_fit_uses_training_only_and_frozen_report_reproduces(self):
        with patch("roamloop_training.study.tasks", wraps=tasks) as sampled:
            choices = fit()
            sampled.assert_called_once_with("train")
            self.assertEqual(len(choices), 8)
        expected = json.loads((Path(__file__).resolve().parents[1] / "results.json").read_text())
        self.assertEqual(json.loads(dumps(report())), expected)
