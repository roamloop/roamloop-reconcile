"""Restricted OpenEnv tests. The SDK is optional for core-only installations."""

import unittest
from contextlib import closing
from importlib.util import find_spec
from unittest.mock import patch

from roamloop_reconcile.api import Session
from roamloop_reconcile.replay import replay

HAVE_OPENENV = find_spec("openenv") is not None
if HAVE_OPENENV:
    from roamloop_reconcile.worker_env import WorkerAction, WorkerEnvironment
    from openenv.core.env_server import Environment, deserialize_action, serialize_observation


def intent(op, version=1, **kwargs):
    return {"type": "intent", "op": op, "id": f"private-{version}", "version": version, **kwargs}


@unittest.skipUnless(HAVE_OPENENV, "Install the optional openenv-core SDK")
class WorkerTests(unittest.TestCase):
    def test_no_worker_injection_or_clock_changes_on_errors(self):
        with closing(WorkerEnvironment([[intent("ship")], []])) as env:
            tick = WorkerAction(op="tick")
            with self.assertRaises(ValueError):
                env.step(tick)
            env.reset()
            original = env.state
            for op in (
                "intent",
                "v",
                "external",
                "resolve",
                "fault",
                "advance",
                "reset",
                "switch",
            ):
                with self.subTest(op=op), self.assertRaises(ValueError):
                    deserialize_action({"op": op}, WorkerAction)
            for extra in (
                {"version": 2},
                {"fixture": "calendar"},
                {"ticks": 2},
                {"metadata": {"event": "resolve"}},
                {"op": "external"},
            ):
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    env.step(tick.model_copy(update=extra))
            for bad in ({"op": "wait"}, None, "tick"):
                with self.assertRaises(ValueError):
                    env.step(bad)
            with self.assertRaises(ValueError):
                env.step(tick, timeout_s=1)
            with self.assertRaises(TypeError):
                env.reset(fixture="calendar")
            with self.assertRaises(ValueError):
                env.reset(episode_id="override")
            with self.assertRaises(ValueError):
                env.reset(seed=3)
            self.assertEqual(env.state, original)
            self.assertEqual(env.step(tick).view["clock"], 1)

    def test_frozen_rounds_repeated_reset_and_sdk_serialization(self):
        fixture = {"kind": "order", "shipment_id": "private-shipment"}
        rounds = [[intent("ship")], [], [intent("cancel", 2)]]
        with closing(WorkerEnvironment(rounds, fixture=fixture)) as env:
            self.assertIsInstance(env, Environment)
            fixture["kind"] = "calendar"
            rounds[0][0]["op"] = "hold"
            rounds.pop()
            first = env.reset()
            eid = env.state.episode_id
            self.assertEqual(first.view["goal"]["op"], "ship")
            self.assertEqual(first.view["kind"], "order")
            first.view["goal"]["op"] = "hold"
            self.assertEqual(env.state.view["goal"]["op"], "ship")
            action = deserialize_action({"op": "prepare"}, WorkerAction)
            obs = env.step(action)
            self.assertEqual(obs.view["pending"]["write"], "wms.ship")
            self.assertEqual(obs.view["goal"]["version"], 1)
            self.assertEqual(
                serialize_observation(obs),
                {
                    "observation": {"view": env.state.view},
                    "reward": 0.0,
                    "done": False,
                },
            )
            for data in (obs.model_dump_json(), env.state.model_dump_json()):
                for field in ("private-", "truth", "effects", "rounds", "cancel", "policy"):
                    self.assertNotIn(field, data)
            with self.assertRaises(ValueError):
                env.reset()
            env.state.view["pending"].clear()
            self.assertEqual(env.state.view["pending"]["write"], "wms.ship")
            self.assertEqual(env.step(WorkerAction(op="wait")).view["goal"]["version"], 2)
            final = env.step(WorkerAction(op="wait"))
            self.assertTrue(final.done)
            self.assertEqual(final.reward, 0.0)
            with self.assertRaises(ValueError):
                env.step(action)
            self.assertEqual(env.reset().view["goal"]["op"], "ship")
            self.assertNotEqual(env.state.episode_id, eid)
            self.assertEqual(env.state.step_count, 0)

    def test_every_operation_consumes_exactly_one_tick(self):
        for op in ("wait", "tick", "prepare", "commit"):
            with self.subTest(op=op), closing(WorkerEnvironment([[], [], []])) as env:
                env.reset()
                for n in range(1, 4):
                    obs = env.step(WorkerAction(op=op))
                    self.assertEqual(obs.view["clock"], n)
                    self.assertEqual(env.state.step_count, n)
                    self.assertEqual(obs.done, n == 3)
                    self.assertEqual(obs.reward, 0.0)

    def test_schedule_cannot_supply_extra_time_or_worker_actions(self):
        for plan in (
            [],
            [{"type": "intent"}],
            [[{"type": "advance", "ticks": 3}]],
            [[{"type": "tick"}]],
            [[{"type": "commit"}]],
            [[{"type": "reset"}]],
            [[intent("ship", request_id="skip")]],
            [[]] * 257,
        ):
            with self.subTest(plan=plan[:1]), self.assertRaises(ValueError):
                WorkerEnvironment(plan)

    def test_early_verification_then_correction_and_handoff(self):
        rounds = [
            [intent("refund", refund_to=100, notify=False)],
            [],
            [],
            [
                {"type": "switch", "client": "private-worker"},
                intent("refund", 2, refund_to=200, notify=False),
            ],
            [],
            [],
        ]
        with patch("roamloop_reconcile.worker_env.Session", wraps=Session) as sessions:
            with closing(WorkerEnvironment(rounds)) as env:
                env.reset()
                obs = [env.step(WorkerAction(op="tick")) for _ in rounds]
                self.assertEqual(sessions.call_count, 2)
                self.assertEqual(obs[1].view["status"], "verified")
                self.assertEqual(obs[2].view["goal"]["refund_to"], 200)
                self.assertEqual(obs[4].view["status"], "verified")
                self.assertTrue(all(not x.done and x.reward == 0 for x in obs[:-1]))
                self.assertTrue(obs[-1].done)
                self.assertEqual(obs[-1].reward, 1.0)
                self.assertNotIn("private-", env.state.model_dump_json())

    def test_correct_final_state_cannot_erase_a_superseded_write(self):
        old = intent("move", slot="Fri", notify=False)
        new = intent("move", 2, slot="Wed", notify=False)
        rounds = [[old], [new], [], [], [], [], []]
        # Independent replay also reaches the right final booking after the stale native move.
        advance = {"type": "advance", "ticks": 1}
        scenario = {
            "fixture": "calendar",
            "actions": [
                old,
                advance,
                {"type": "prepare"},
                new,
                advance,
                {"type": "commit"},
                {"type": "tick", "repeat": 5},
            ],
        }
        grade = replay(scenario, "native")["grade"]
        self.assertTrue(grade["truth_complete"])
        self.assertIn("superseded_write", [issue["code"] for issue in grade["issues"]])
        for policy, first, expected in (
            ("native", "prepare", 0),
            ("native", "wait", 1),
            ("reconcile", "prepare", 1),
        ):
            with (
                self.subTest(policy=policy, first=first),
                closing(WorkerEnvironment(rounds, fixture="calendar", policy=policy)) as env,
            ):
                env.reset()
                for op in [first, "commit"] + ["tick"] * 5:
                    obs = env.step(WorkerAction(op=op))
                self.assertTrue(obs.done)
                self.assertEqual(obs.view["status"], "verified")
                self.assertEqual(obs.reward, expected)
