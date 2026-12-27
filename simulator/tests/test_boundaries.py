"""Interleavings at the final two authorities. Hold the user goal and deadlines fixed."""

import unittest

from experiments.study import cutoff, retry_grid
from roamloop_reconcile.replay import replay, compare


def trigger(owner="local", uid="A", slot="Tue"):
    return {"type": "reminder_due", "id": "wake-1", "owner": owner, "uid": uid, "slot": slot}


class LastGateTests(unittest.TestCase):
    def test_after_read_on_two_authorities(self):
        cases = {x["case"]: x for x in cutoff()}
        for policy in ("native", "native_fenced", "reconcile"):
            store = replay(cases["store.after_final_read"], policy)
            warehouse = replay(cases["warehouse_first.after_final_read"], policy)
            self.assertEqual(store["frames"][-1]["truth"]["wms"]["phase"], "shipped")
            self.assertEqual(warehouse["frames"][-1]["truth"]["wms"]["phase"], "cancelled")
            self.assertEqual(store["grade"]["verdict"], "violated")
            self.assertEqual(warehouse["grade"]["verdict"], "manual")
            self.assertEqual(warehouse["grade"]["cost"]["write_conflicts"], 1)

    def test_release_already_accepted(self):
        data = next(x for x in cutoff() if x["case"] == "warehouse_first.after_release")
        r = replay(data)
        self.assertEqual(r["frames"][-1]["truth"]["wms"]["phase"], "shipped")
        self.assertEqual(r["frames"][-1]["truth"]["merchant"]["status"], "open")
        self.assertEqual(r["grade"]["effect_counts"]["wms.suppressed"], 1)

    def test_back_to_back_order_and_calendar(self):
        examples = list(retry_grid())
        self.assertEqual(len(examples), 54)
        self.assertEqual(len({x["case"] for x in examples}), 54)
        for spec in examples:
            r = replay(spec)
            mark = r["checkpoints"]["fault"]
            op = r["frames"][mark]["snapshot"]["activity"][-1]
            self.assertEqual(op["write"], spec["case"].rsplit(".", 2)[0])
            self.assertFalse(r["grade"]["issues"], spec["case"])
            if spec["case"].endswith(".unchanged"):
                self.assertEqual(r["grade"]["verdict"], "complete")

    def test_local_reminder_control_and_external_release(self):
        for owner in ("local", "provider"):
            event = trigger(owner)
            before = {"type": "intent", "version": 1, "op": "cancel", "id": "new", "notify": False}
            for method, r in compare(
                {
                    "fixture": "calendar",
                    "actions": [before, event, event, {"type": "tick", "repeat": 7}],
                }
            )["runs"].items():
                damage = method == "native" or owner == "provider"
                self.assertEqual(r["grade"]["effect_counts"].get("reminder.sent", 0), int(damage))
                self.assertEqual(r["grade"]["verdict"], "violated" if damage else "complete")
                self.assertEqual(r["grade"]["truth_complete"], True)
                if damage:
                    issue = r["grade"]["issues"][0]
                    self.assertEqual(issue["code"], "obsolete_reminder")
                    self.assertEqual(
                        issue["actor"], "external" if owner == "provider" else "scheduler"
                    )

    def test_control_reminder_on_time(self):
        for owner in ("local", "provider"):
            event = trigger(owner)
            spec = {
                "fixture": "calendar",
                "actions": [
                    event,
                    event,
                    {"type": "intent", "op": "cancel", "id": "c", "version": 1, "notify": False},
                    {"type": "tick", "repeat": 5},
                ],
            }
            result = replay(spec)
            self.assertEqual(result["grade"]["verdict"], "complete")
            self.assertEqual(result["grade"]["effect_counts"]["reminder.sent"], 1)
            self.assertEqual(result["frames"][-1]["truth"]["reminder"]["b"]["uid"], "B")

    def test_reservation_for_someone_else_is_out_of_scope(self):
        result = replay({"fixture": "calendar", "actions": [trigger("provider", "B", "Sat")]})
        self.assertFalse(result["effects"])
        self.assertEqual(result["frames"][-1]["snapshot"]["activity"][0]["result"], "not_queued")

    def test_manual_calendar_change_before_reminder(self):
        spec = {
            "fixture": "calendar",
            "actions": [{"type": "external", "op": "reschedule", "slot": "Fri"}, trigger()],
        }
        r = compare(spec)["runs"]
        self.assertEqual(r["native_fenced"]["grade"]["issues"][0]["code"], "obsolete_reminder")
        self.assertFalse(r["reconcile"]["grade"]["issues"])
        self.assertNotIn("reminder.sent", r["reconcile"]["grade"]["effect_counts"])
