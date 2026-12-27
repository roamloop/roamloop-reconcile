"""Runner regressions. Only the synthetic answer-free folder is for first-pass reviewers."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


class Replays(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mapping, cls.cards = run.materials()
        with (
            patch("socket.socket", side_effect=AssertionError("socket opened")),
            patch("socket.getaddrinfo", side_effect=AssertionError("network lookup")),
        ):
            cls.report = run.report(cls.mapping, cls.cards, rehearse=True)
        cls.by_case = {r["case"]: r for r in cls.report["results"]}

    def test_summary_and_controls(self):
        self.assertEqual(self.report["mode"], "rehearsal")
        self.assertTrue(self.report["synthetic_only"])
        self.assertFalse(self.report["external_execution_verified"])
        self.assertEqual(self.report["case_count"], 8)
        self.assertEqual(
            self.report["decision_counts"],
            {"evidence_clear": 1, "observe": 1, "review": 6},
        )
        self.assertEqual(self.by_case["both_cancelled"]["decision"], "evidence_clear")
        self.assertEqual(self.by_case["open_order"]["decision"], "observe")
        self.assertTrue(
            all(x["attempts"][-1]["phase"] == "done" for x in self.by_case.values())
        )

    def test_marginal_totals_are_insufficient(self):
        row = self.by_case["same_totals_different_boxes"]
        self.assertEqual(row["other_decision"], "evidence_clear")
        self.assertEqual(row["decision"], "review")
        self.assertEqual(len(row["unit_differences"]), 4)
        for field in ("shipment", "product", "inventory"):
            for value in {x[field] for x in row["unit_differences"]}:
                diffs = [x for x in row["unit_differences"] if x[field] == value]
                self.assertEqual(
                    sum(x["expected"] for x in diffs), sum(x["observed"] for x in diffs)
                )

    def test_normal_warehouse_first_can_add_review(self):
        row = self.by_case["warehouse_first"]
        self.assertEqual(row["decision"], "review")
        self.assertEqual(row["read_pairs"], 6)
        self.assertEqual(
            [x["phase"] for x in row["attempts"]], ["retry", "retry", "done"]
        )
        self.assertEqual(row["attempts"][-1]["reasons"], ["warehouse_before_trigger"])
        self.assertFalse(row["unit_differences"])
        self.assertFalse(row["completed_seen"])
        self.assertEqual(
            {k for k, v in self.by_case.items() if v["comparison"] == "different"},
            {"warehouse_first", "same_totals_different_boxes"},
        )

    def test_mixed_parcels_and_native_request_are_different_paths(self):
        row = self.by_case["one_completed"]
        self.assertEqual(row["route"], "shipment_api")
        self.assertEqual(row["completed_seen"], ["12"])
        self.assertEqual(row["other_decision"], "review")
        native = self.by_case["one_request"]
        self.assertEqual(native["route"], "native_request")
        self.assertFalse(native["completed_seen"])
        self.assertIn(
            "partial_or_unconfirmed_cancel", native["attempts"][-1]["reasons"]
        )

    def test_earlier_adverse_evidence_survives_retry(self):
        row = self.by_case["conflicting_reads"]
        self.assertIn("movement_during_read", row["attempts"][0]["reasons"])
        self.assertEqual(row["read_pairs"], 4)
        self.assertIn("completion_seen", row["attempts"][-1]["reasons"])
        self.assertEqual(row["completed_seen"], ["12"])

    def test_last_page_does_not_prove_visibility(self):
        row = self.by_case["missing_fulfillment"]
        self.assertEqual([x["missing"] for x in row["scope_changes"]], [[302], [312]])
        self.assertEqual(row["other_decision"], "review")

    def test_shared_omission_is_undetectable(self):
        mapping, cases = run.materials()
        order = mapping["orders"][0]
        order["allocations"] = [a for a in order["allocations"] if a["fo"] == 301]
        card = cases["missing_fulfillment"]
        for parcel in card["reads"][0]["shipbob"]["shipments"]:
            parcel["products"] = [p for p in parcel["products"] if p["id"] == 401]
        self.assertEqual(run.run_case(mapping, card)["decision"], "evidence_clear")


class Worksheet(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "packet"
        self.start = self.cli("--prepare")
        self.path = self.folder / "choices.json"
        self.blank = json.loads(self.path.read_bytes())
        self.choices = {
            **self.blank,
            "method": "manual",
            "decisions": dict.fromkeys(self.blank["decisions"], "review"),
        }

    def cli(self, action, *, error=False):
        out, err = StringIO(), StringIO()
        with (
            patch.object(sys, "argv", ["run.py", action, str(self.folder)]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            status = run.main()
        self.assertEqual(status, 2 if error else 0, err.getvalue())
        self.assertFalse(out.getvalue() if error else err.getvalue())
        return json.loads(err.getvalue() if error else out.getvalue())

    def save(self):
        self.path.write_text(json.dumps(self.choices), encoding="utf-8")

    def test_preparation_is_unscored_and_non_destructive(self):
        self.assertEqual(
            set(x.name for x in self.folder.iterdir()),
            {"cards.json", "choices.json", "READ_FIRST.md"},
        )
        all_text = "".join(x.read_text(encoding="utf-8") for x in self.folder.iterdir())
        for label in (
            *run.materials()[1],
            "reasons",
            "other_decision",
            "comparison_counts",
            "unit_differences",
        ):
            self.assertNotIn(label, all_text)
        self.assertEqual(set(self.blank["decisions"].values()), {None})
        self.assertEqual(self.cli("--prepare", error=True)["error"], "FileExistsError")
        self.assertEqual(self.blank, json.loads(self.path.read_bytes()))

    def test_record_without_scoring_and_compare_self_report(self):
        self.save()
        with patch.object(
            run, "run_case", side_effect=AssertionError("scoring too early")
        ):
            record = self.cli("--record")
        self.assertEqual(set(record), {"schema", "packet", "choices_digest", "method"})
        compared = self.cli("--compare")
        self.assertEqual(record["packet"], self.start["packet"])
        self.assertEqual(compared["choices_digest"], record["choices_digest"])
        self.assertEqual(compared["mode"], "self_reported")
        self.assertFalse(compared["external_execution_verified"])
        self.assertEqual(
            compared["comparison_counts"], {"same": 6, "different": 2, "unavailable": 0}
        )
        self.assertEqual(compared, self.cli("--compare"))
        self.choices["method"] = "workflow"
        self.choices["decisions"]["C08"] = "no_result"
        self.save()
        changed = self.cli("--compare")
        self.assertNotEqual(compared["choices_digest"], changed["choices_digest"])
        self.assertEqual(changed["comparison_counts"]["unavailable"], 1)
        self.assertEqual(changed["results"][-1]["comparison"], "unavailable")

    def test_incomplete_extra_duplicate_and_invalid_choices_fail_closed(self):
        self.cli("--compare", error=True)
        self.choices["decisions"]["C01"] = "arbitrary-note"
        self.save()
        self.assertNotIn("arbitrary-note", str(self.cli("--compare", error=True)))
        self.choices["decisions"]["C01"] = "review"
        self.choices["extra"] = "private"
        self.save()
        self.cli("--record", error=True)
        self.path.write_text('{"abc":1,"abc":2}', encoding="utf-8")
        self.assertEqual(self.cli("--compare", error=True)["error"], "duplicate_keys")

    def test_unrelated_packet_cannot_be_scored(self):
        self.choices["packet"] = "0" * 64
        self.save()
        self.assertEqual(
            self.cli("--compare", error=True)["error"], "wrong_choices_file"
        )

    def test_card_and_readable_worksheet_must_match(self):
        self.save()
        guide = self.folder / "READ_FIRST.md"
        guide.write_text("edited", encoding="utf-8")
        self.assertEqual(
            self.cli("--compare", error=True)["error"], "changed_worksheet"
        )
        path = self.folder / "cards.json"
        packet = json.loads(path.read_bytes())
        packet["cards"]["C01"] = packet["cards"]["C02"]
        path.write_text(json.dumps(packet), encoding="utf-8")
        self.assertEqual(
            self.cli("--compare", error=True)["error"], "changed_or_repeated_card"
        )


if __name__ == "__main__":
    unittest.main()
