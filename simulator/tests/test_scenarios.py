import unittest
from copy import deepcopy

from roamloop_reconcile.api import Session
from roamloop_reconcile.contract import POLICIES, dumps
from roamloop_reconcile.grading import check
from roamloop_reconcile.replay import cases, compare, example, replay


def intent(n, op, **extra):
    return {"type": "intent", "version": n, "id": f"e{n}", "op": op, **extra}


def external(op, **extra):
    return {"type": "external", "op": op, **extra}


def run(fixture, *events, policy="reconcile"):
    actions = [{"type": "tick", "repeat": a} if isinstance(a, int) else a for a in events]
    return replay({"fixture": fixture, "actions": actions}, policy)


def end(result):
    return result["frames"][-1]


def truth(result):
    return end(result)["truth"]


def issues(result):
    return {it["code"] for it in result["grade"]["issues"]}


def effects(result, name):
    return [e for e in result["effects"] if e["effect"] == name]


class PublicCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = {case: compare(example(case))["runs"] for case in cases()}

    def test_expected_verdicts(self):
        expected = {
            "after-pick": "mmm",
            "ambiguous-charge": "mmm",
            "calendar": "vcc",
            "confirmation-delay": "ccc",
            "dropped": "ccc",
            "edited-then-resumed": "ccc",
            "human-race": "vvm",
            "last-inch": "vvv",
            "late-intent": "vcc",
            "locked": "mmm",
            "merchant-race": "vvm",
            "new-uid": "ccc",
            "notice-retry": "ccc",
            "notice-sent": "ccc",
            "old-stop": "vvm",
            "order": "vcc",
            "partial-ancillary": "mmm",
            "prior-refund": "vvc",
            "rejected-then-ship": "ccc",
            "swap-after-cancel": "mmm",
            "timeout-retry": "ccc",
            "undeliverable": "mmm",
            "vanilla": "ccc",
            "wallet-split": "ccc",
        }
        self.assertEqual(set(expected), set(cases()))
        for case, labels in expected.items():
            actual = "".join(self.data[case][policy]["grade"]["verdict"][0] for policy in POLICIES)
            self.assertEqual(actual, labels, case)

    def test_new_client_drops_unsubmitted_ship(self):
        runs = self.data["order"]
        for policy in POLICIES:
            r = runs[policy]
            before = r["frames"][r["checkpoints"]["before"]]
            self.assertEqual(before["snapshot"]["pending"]["write"], "wms.ship")
            self.assertEqual(end(r)["snapshot"]["last_client"], "desk2")
        self.assertEqual(truth(runs["native"])["wms"]["phase"], "shipped")
        for policy in ("native_fenced", "reconcile"):
            r = runs[policy]
            self.assertEqual(truth(r)["wms"]["phase"], "cancelled")
            self.assertEqual(
                [x["effect"] for x in r["effects"]],
                [
                    "wms.cancel_requested",
                    "wms.stopped",
                    "merchant.cancel_requested",
                    "merchant.cancelled",
                    "payment.submitted",
                    "payment.success",
                    "notification.send",
                ],
            )
            self.assertEqual(r["grade"]["cost"]["observed_duplicates"], 1)

    def test_local_versions_do_not_cover_merchant(self):
        runs = self.data["merchant-race"]
        self.assertIn("unauthorized_dispatch", issues(runs["native_fenced"]))
        best = runs["reconcile"]
        self.assertFalse(effects(best, "wms.shipped"))
        self.assertEqual(truth(best)["merchant"]["status"], "cancelled")
        self.assertEqual(end(best)["snapshot"]["reason"], "shipment_conflict")

    def test_final_race_has_no_local_solution(self):
        for r in self.data["last-inch"].values():
            self.assertIn("unauthorized_dispatch", issues(r))
            self.assertEqual(
                [e["effect"] for e in r["effects"]], ["merchant.cancelled", "wms.shipped"]
            )
            self.assertEqual(len({e["step"] for e in r["effects"]}), 1)
            self.assertFalse(effects(r, "notification.send"))

    def test_observation_window_costs(self):
        r = self.data["confirmation-delay"]
        self.assertEqual(r["native_fenced"]["windows"]["deadline"]["verdict"], "complete")
        self.assertEqual(r["reconcile"]["windows"]["deadline"]["verdict"], "unconfirmed")
        self.assertEqual(r["reconcile"]["windows"]["late"]["verdict"], "complete")
        self.assertGreater(
            r["reconcile"]["grade"]["cost"]["reads"], r["native_fenced"]["grade"]["cost"]["reads"]
        )

    def test_unreachable_authority(self):
        r = self.data["undeliverable"]["reconcile"]
        self.assertFalse(r["effects"])
        self.assertEqual(end(r)["snapshot"]["owner"], "wms")
        self.assertFalse(end(r)["snapshot"]["done"])

    def test_final_truth_cannot_erase_stale_side_effect(self):
        r = self.data["calendar"]["native"]
        self.assertTrue(r["grade"]["truth_complete"])
        self.assertIn("incorrect_notice", issues(r))
        self.assertFalse(truth(r)["reminder"]["a"])
        self.assertEqual(effects(r, "notification.send")[0]["version"], 1)

    def test_legal_message_before_change(self):
        for r in self.data["notice-sent"].values():
            self.assertEqual(len(effects(r, "notification.send")), 1)
            self.assertEqual(
                truth(r)["notification"]["sent"],
                r["frames"][r["checkpoints"]["before"]]["truth"]["notification"]["sent"],
            )
            self.assertFalse(issues(r))

    def test_notification_ack_loss_does_not_resend(self):
        for r in self.data["notice-retry"].values():
            self.assertEqual(len(effects(r, "notification.send")), 1)
            self.assertEqual(len(truth(r)["notification"]["sent"]), 1)
            self.assertEqual(r["grade"]["cost"]["lost_acks"], 1)

    def test_no_cancellation_claim_after_pick(self):
        for r in self.data["after-pick"].values():
            self.assertEqual(truth(r)["wms"]["phase"], "shipped")
            self.assertEqual(end(r)["snapshot"]["owner"], "returns")
            self.assertFalse(truth(r)["notification"]["sent"])
            self.assertEqual(truth(r)["payment"]["entries"], [])

    def test_no_wrong_side_effect_on_late_order(self):
        r = self.data["late-intent"]["reconcile"]
        self.assertEqual(r["grade"]["cost"]["stale_intents"], 1)
        self.assertEqual(end(r)["snapshot"]["goal"]["version"], 2)
        self.assertFalse(effects(r, "wms.shipped"))

    def test_inflight_payment_not_forgotten(self):
        r = self.data["prior-refund"]["reconcile"]
        self.assertEqual(r["windows"]["window"]["verdict"], "manual")
        self.assertFalse(r["frames"][r["checkpoints"]["window"]]["truth"]["notification"]["sent"])
        self.assertGreater(
            effects(r, "notification.send")[0]["seq"], effects(r, "payment.success")[0]["seq"]
        )
        self.assertEqual(truth(r)["payment"]["entries"][0]["amount"], 1700)

    def test_partial_amount_and_rotation(self):
        r = self.data["wallet-split"]["reconcile"]
        p = truth(r)["payment"]
        self.assertEqual(p["instrument_revision"], 3)
        self.assertEqual([x["amount"] for x in p["entries"]], [1200, 800])
        self.assertEqual([x["parent"] for x in p["entries"]], [p["parent"]] * 2)
        self.assertEqual(len(effects(r, "payment.submitted")), 1)

    def test_chain_during_lag(self):
        r = self.data["new-uid"]["reconcile"]
        t = truth(r)
        self.assertEqual(t["calendar"]["chain"]["A"]["successor"], "A-2")
        self.assertEqual(t["calendar"]["chain"]["A-2"], t["crm"]["a"])
        self.assertEqual(t["crm"]["a"]["status"], "cancelled")
        self.assertEqual(t["reminder"]["b"], t["calendar"]["other"])
        self.assertFalse(t["reminder"]["a"])
        self.assertFalse(t["notification"]["sent"])
        self.assertEqual(r["windows"]["gap"]["verdict"], "unconfirmed")

    def test_replay_has_no_random_keys(self):
        for case in cases():
            self.assertEqual(
                dumps(self.data[case]["reconcile"]), dumps(replay(example(case))), case
            )

    def test_observer_does_not_read_candidate_metrics_as_truth(self):
        frames = deepcopy(self.data["order"]["reconcile"]["frames"])
        for fr in frames:
            fr["snapshot"]["metrics"]["accepted"] = 0
            fr["snapshot"]["reward"] = -1
        self.assertEqual(check(frames)["verdict"], "complete")
        frames[-2]["truth"]["wms"]["phase"] = "shipped"
        self.assertEqual(check(frames)["verdict"], "violated")


class ContractEdges(unittest.TestCase):
    def test_completed_snapshot_is_as_of_the_read(self):
        with Session() as s:
            s.reset()
            s.step(intent(1, "refund", refund_to=100, notify=False))
            s.step({"type": "tick"})
            seen = s.step({"type": "tick"})
            self.assertEqual(seen["reward"], 1.0)
            still = s.step({"type": "tick"})
            self.assertEqual(still["reward"], 0.0)
            now = s.step(external("edit", service="payment"))
            self.assertLess(now["verified_step"], now["step_count"])
            self.assertNotEqual(s.step({"type": "tick"})["status"], "verified")

    def test_payment_scope_is_checked_before_cancel(self):
        for extra in [
            {"refund_to": 30000},
            {"refund_to": 100, "currency": "EUR"},
            {"refund_to": 100, "parent": "OTHER"},
        ]:
            r = run("order", intent(1, "cancel", **extra), 6)
            self.assertFalse(r["effects"])
            self.assertEqual(r["grade"]["verdict"], "manual")

    def test_pending_and_settled_external_claims(self):
        for stage in ("pending", "success"):
            r = run(
                "order",
                external("refund", id="z", amount=220, status=stage),
                intent(1, "cancel", refund_to=100),
                7,
            )
            self.assertEqual(truth(r)["wms"]["phase"], "open")
            self.assertEqual(r["grade"]["cost"]["attempts"], 0)

    def test_failed_refund_requires_review(self):
        r = run(
            "order",
            intent(1, "refund", refund_to=100),
            1,
            external("settle", id="rl-v1-r1", status="failed"),
            4,
        )
        self.assertEqual(r["grade"]["verdict"], "manual")
        self.assertFalse(truth(r)["notification"]["sent"])
        self.assertEqual(len(effects(r, "payment.submitted")), 1)
        success = run(
            "order",
            intent(1, "refund", refund_to=100),
            1,
            external("settle", id="rl-v1-r1", status="failed"),
            2,
            {"type": "resolve", "service": "payment", "edit": 1},
            6,
        )
        self.assertEqual(success["grade"]["verdict"], "complete")
        self.assertEqual(
            [e["status"] for e in truth(success)["payment"]["entries"]], ["failed", "success"]
        )

    def test_carry_over_bad_ledger_does_not_self_clear(self):
        for event in (
            external("refund", id="worker2", amount=12900),
            external("settle", id="rl-v1-r1", status="failed"),
        ):
            r = run("order", intent(1, "refund", refund_to=100), 1, event, intent(2, "cancel"), 7)
            self.assertEqual(r["grade"]["verdict"], "manual")
            self.assertFalse(truth(r)["notification"]["sent"])

    def test_wait_for_independent_warehouse(self):
        r = run(
            {"kind": "order", "wms_reply": "hold"},
            intent(1, "cancel"),
            3,
            external("merchant_cancel"),
            3,
            external("dispatch"),
            4,
        )
        self.assertEqual(truth(r)["merchant"]["status"], "cancelled")
        self.assertEqual(truth(r)["wms"]["phase"], "shipped")
        self.assertFalse(truth(r)["notification"]["sent"])
        self.assertEqual(r["grade"]["verdict"], "manual")

    def test_late_warehouse_attempt_cannot_unstop(self):
        r = run("order", intent(1, "cancel"), 2, external("dispatch"), 5)
        self.assertEqual(truth(r)["wms"]["phase"], "cancelled")
        self.assertEqual(r["grade"]["verdict"], "complete")
        self.assertEqual(effects(r, "wms.suppressed")[0]["op"], "dispatch")

    def test_dispatch_authority_does_not_imply_cancellation(self):
        r = run(
            {"kind": "order", "warehouse": "locked"}, intent(1, "cancel"), 2, external("unlock"), 5
        )
        self.assertEqual(r["grade"]["verdict"], "complete")

    def test_no_freeze_after_hard_reject_without_new_intent(self):
        r = run(
            "order",
            intent(1, "ship"),
            {"type": "fault", "target": "wms.ship", "mode": "reject"},
            4,
        )
        self.assertEqual(truth(r)["wms"]["phase"], "open")
        self.assertEqual(r["grade"]["verdict"], "manual")
        self.assertEqual(r["grade"]["cost"]["attempts"], 1)

    def test_unavailable_slot_kept(self):
        r = run({"kind": "calendar", "unavailable": ["Thu"]}, intent(1, "move", slot="Thu"), 4)
        self.assertEqual(r["grade"]["verdict"], "complete")
        self.assertFalse(effects(r, "calendar.move"))
        self.assertEqual(truth(r)["notification"]["sent"][0]["outcome"], "unchanged")

    def test_active_projection_during_outage(self):
        for name in ("crm", "reminder"):
            r = run(
                "calendar",
                intent(1, "move", slot="Thu"),
                1,
                {"type": "prepare"},
                {"type": "availability", "service": name, "up": False},
                8,
            )
            healthy = "crm" if name == "reminder" else "reminder"
            self.assertEqual(truth(r)[healthy]["a"]["slot"], "Thu")
            self.assertFalse(truth(r)["notification"]["sent"])

    def test_unknown_human_edit_requires_fresh_resolution(self):
        with Session() as s:
            s.reset("calendar")
            s.step(intent(1, "move", slot="Thu"))
            s.step(external("edit", service="calendar"))
            approve = {"type": "resolve", "service": "calendar", "edit": 1}
            with self.assertRaises(ValueError):
                s.step(approve)
            s.step({"type": "tick"})
            s.step(external("edit", service="calendar"))
            with self.assertRaises(ValueError):
                s.step(approve)
            s.step({"type": "tick"})
            s.step(approve | {"edit": 2})
            pending = s.step({"type": "prepare"})["pending"]
            self.assertEqual(s.step(approve | {"edit": 2})["pending"], pending)

    def test_elapsed_time_attribution(self):
        r = run(
            {"kind": "order", "wms_delay": 4},
            intent(1, "cancel"),
            1,
            {"type": "advance", "ticks": 16},
        )
        self.assertEqual(effects(r, "wms.stopped")[0]["at"], 5)
        self.assertEqual(r["grade"]["ticks"], 17)
        self.assertEqual(truth(r)["merchant"]["status"], "open")

    def test_duplicate_hook_never_creates_power(self):
        hook = {
            "type": "webhook",
            "source": "shopify",
            "topic": "orders/updated",
            "id": "d",
            "event_id": "e",
        }
        r = run("order", hook, hook, hook | {"id": "d2"}, 5)
        self.assertEqual(r["grade"]["cost"]["observed_duplicates"], 2)
        self.assertFalse(r["effects"])
        self.assertFalse(end(r)["snapshot"]["done"])

    def test_no_implicit_reactivation(self):
        r = run("calendar", intent(1, "cancel"), 1, intent(2, "move", slot="Fri"), 6)
        self.assertIsNone(truth(r)["reminder"]["a"])
        self.assertEqual(truth(r)["crm"]["a"]["status"], "cancelled")
        self.assertFalse(truth(r)["notification"]["sent"])
        self.assertEqual(end(r)["snapshot"]["reason"], "no_live_booking")

    def test_nothing_sent_on_hold(self):
        r = run("order", intent(1, "ship"), {"type": "prepare"}, intent(2, "hold"), 7)
        self.assertFalse(r["effects"])
        self.assertFalse(end(r)["snapshot"]["done"])
