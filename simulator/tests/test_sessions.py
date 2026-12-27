import concurrent.futures
import json
import sqlite3
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from roamloop_reconcile.api import Session
from roamloop_reconcile.contract import fixture, loads
from roamloop_reconcile.replay import replay

ROOT = Path(__file__).resolve().parents[1]
TICK = {"type": "tick"}
INTENT = {"type": "intent", "id": "r", "version": 1, "op": "refund", "refund_to": 340}


class Sessions(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "session.sqlite"

    def test_reset_is_explicit(self):
        with Session(self.path) as s:
            with self.assertRaises(ValueError):
                s.step(TICK)
            old = s.reset()
            s.step(INTENT | {"request_id": "step-1"})
            new = s.reset("calendar")
            self.assertGreater(new["revision"], old["revision"])
            self.assertNotEqual(new["episode_id"], old["episode_id"])
            with self.assertRaisesRegex(ValueError, "episode"):
                s.step(TICK | {"episode_id": old["episode_id"]})
            with self.assertRaises(ValueError):
                s.step(INTENT | {"request_id": "step-1"})
            self.assertEqual(s.state(), new)
            self.assertEqual(
                [r["action"]["type"] for r in s.history()], ["reset", "intent", "reset"]
            )

    def test_namespace_isolation_and_policy_seal(self):
        with Session(self.path, "a") as s, Session(self.path, "b") as other:
            s.reset()
            initial = other.reset("calendar")
            for e in [INTENT, TICK, TICK]:
                s.step(e)
            self.assertEqual(other.state(), initial)
            self.assertEqual(len(other.history()), 1)
            with Session(self.path, "a", "native") as third:
                with self.assertRaisesRegex(ValueError, "policy"):
                    third.state()

    def test_no_raw_service_truth_in_worker_view(self):
        with Session(self.path) as s:
            state = s.reset()
            self.assertNotIn("truth", state)
            self.assertFalse(state["observed"])
            s.step({"type": "external", "op": "rotate"})
            self.assertFalse(s.state()["observed"])
            s.step(INTENT)
            order = s.step(TICK)
            self.assertEqual(order["observed"]["payment"]["instrument_revision"], 2)
            self.assertEqual(order["observed"]["payment"]["entries"], [])
            self.assertEqual(s.audit()["truth"]["payment"]["entries"][0]["amount"], 340)

    def test_same_request_new_client_no_second_tick(self):
        with Session(self.path, client_id="first") as s:
            s.reset()
            s.step(INTENT)
            run = TICK | {"request_id": "req-1", "expected_revision": 1}
            saved = s.step(run)
        with Session(self.path, client_id="second") as other:
            self.assertEqual(other.step(run), saved)
            confirmation = other.step(TICK)
            self.assertEqual(other.step(run), confirmation)
            with self.assertRaises(ValueError):
                other.step({"type": "commit", "request_id": "req-1"})
            self.assertEqual(len(other.history()), 4)
            self.assertEqual(other.history()[-1]["client"], "second")

    def test_multiclient_contention(self):
        count = 8
        with Session(self.path) as s:
            s.reset()
            current = s.step(INTENT)
        threads = threading.Barrier(count)

        def work(i):
            with Session(self.path, client_id=f"c{i}") as actor:
                threads.wait(timeout=20)
                try:
                    actor.step(TICK | {"expected_revision": current["revision"]})
                except ValueError as exc:
                    self.assertIn("revision", str(exc))
                    return 0
                return 1

        with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
            self.assertEqual(sum(pool.map(work, range(count))), 1)
        with Session(self.path) as s:
            self.assertEqual(s.state()["revision"], current["revision"] + 1)
            self.assertEqual(len(s.audit()["effects"]), 1)

    def test_real_process_exit_with_committed_provider_and_no_ack(self):
        # Process A exits without cleanup immediately after the injected split outcome.
        code = """
from roamloop_reconcile.api import Session
import os, sys
s=Session(sys.argv[1],client_id="one")
s.reset()
s.step({"type":"intent","op":"refund","refund_to":900,"version":1,"id":"q"})
s.step({"type":"fault","target":"payment.refund","mode":"crash_after"})
s.step({"type":"tick","request_id":"undelivered"})
os._exit(52)
"""
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code, str(self.path)],
            cwd=ROOT,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 52, proc.stderr)
        with Session(self.path, client_id="two") as s:
            saved = s.state()
            self.assertEqual(saved["reason"], "interrupted")
            self.assertEqual(saved["last_client"], "one")
            self.assertEqual(s.step(TICK | {"request_id": "undelivered"}), saved)
            for _ in range(6):
                s.step(TICK)
            self.assertTrue(s.state()["done"])
            self.assertEqual(
                [e["effect"] for e in s.audit()["effects"]],
                ["payment.submitted", "payment.success", "notification.send"],
            )
            self.assertEqual(s.history()[-1]["client"], "two")

    def test_foreign_file_is_not_repurposed(self):
        conn = sqlite3.connect(self.path)
        conn.execute("CREATE TABLE other(a TEXT)")
        conn.close()
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            Session(self.path)
        self.assertEqual(self.path.read_bytes(), original)

    def test_no_path_in_fixture(self):
        with Session() as s:
            original = s.reset()
            for invalid in (
                "file:x",
                "../x",
                {"kind": "order", "db": "file"},
                {"kind": "order", "callback": "network"},
            ):
                with self.assertRaises(ValueError):
                    s.reset(invalid)
                self.assertEqual(s.state(), original)

    def test_conflicts_and_validation_are_atomic(self):
        with Session() as s:
            s.reset()
            h = {
                "type": "webhook",
                "id": "d",
                "source": "shopify",
                "topic": "orders/updated",
                "seq": 7,
            }
            s.step(h)
            state = s.step(INTENT)
            bad = [
                None,
                [],
                {},
                TICK | {"repeat": 4},
                TICK | {"expected_revision": True},
                TICK | {"callback": "other"},
                TICK | {"request_id": "bad id"},
                h | {"seq": 6},
                h | {"id": "d2", "event_id": "d", "seq": 1},
                INTENT | {"id": "different"},
                INTENT | {"version": 2},
                {"type": "fault", "target": "unregistered", "mode": "drop"},
                {
                    "type": "fault",
                    "target": "payment.refund",
                    "mode": "merchant_cancel_after_read",
                },
                {"type": "external", "op": "refund", "amount": 1.0, "id": "r2"},
                {"type": "intent", "id": "q", "version": 2, "op": "refund", "refund_to": True},
                {"type": "intent", "id": "q", "version": 2, "op": "refund", "refund_to": 0},
                {"type": "intent", "id": "q", "version": 2, "op": "hold", "notify": True},
            ]
            for action in bad:
                with self.subTest(action=action):
                    with self.assertRaises(ValueError):
                        s.step(action)
                    self.assertEqual(state, s.state())
            self.assertEqual(len(s.history()), 3)

    def test_strict_json(self):
        for x in ('{"a":1,"a":1}', '{"a":NaN}', '{"quantity":Infinity}'):
            with self.assertRaises(ValueError):
                loads(x)
        for f in (
            {"kind": "order", "refunded": 15000},
            {"kind": "calendar", "unavailable": 1},
            {"kind": "order", "payment_delay": 0},
            {"kind": "order", "notify_delay": False},
        ):
            with self.assertRaises(ValueError):
                fixture(f)

    def test_replay_limit_and_namespace(self):
        for actions in (
            [{"type": "tick", "repeat": 0}],
            [{"type": "tick", "repeat": 513}],
            [{"type": "advance", "repeat": 3}],
            [{"type": "switch", "client": "folder/file"}],
            [{"type": "checkpoint", "name": "x"}] * 2,
        ):
            with self.assertRaises(ValueError):
                replay({"fixture": "order", "actions": actions})

    def cli(self, *args, stdin=None):
        return subprocess.run(
            [sys.executable, "-B", "-m", "roamloop_reconcile", *args],
            capture_output=True,
            text=True,
            input=stdin,
            cwd=ROOT,
            timeout=30,
        )

    def test_cli_persistence(self):
        for name, data in (("reset", None), ("step", INTENT), ("step", TICK)):
            result = self.cli(
                name, "--db", str(self.path), stdin=json.dumps(data) if data else None
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        audit = self.cli("audit", "--db", str(self.path))
        self.assertEqual(json.loads(audit.stdout)["truth"]["payment"]["entries"][0]["amount"], 340)
        self.assertEqual(len(json.loads(self.cli("history", "--db", str(self.path)).stdout)), 3)

    def test_cli_compare_stdin(self):
        data = {
            "fixture": "order",
            "actions": [INTENT, TICK, {"type": "switch", "client": "b"}, TICK],
        }
        proc = self.cli("compare", "-", stdin=json.dumps(data))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for k, row in json.loads(proc.stdout)["runs"].items():
            self.assertEqual(row, replay(data, k))

    def test_cli_bad_payload_omits_input(self):
        for raw in (
            '{"fixture":"no","actions":[],"extra":"secretfixture"}',
            '{"actions": secretfixture}',
        ):
            proc = self.cli("compare", "-", stdin=raw)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn("secretfixture", proc.stderr)
            self.assertEqual(proc.stdout, "")
            self.assertNotIn("Traceback", proc.stderr)
