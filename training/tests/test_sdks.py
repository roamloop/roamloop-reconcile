import asyncio
import unittest
from contextlib import closing
from importlib.util import find_spec

from roamloop_reconcile.contract import dumps
from roamloop_training.catalog import tasks
from roamloop_training.game import baseline, grade
from roamloop_training.sdk import transitions, verify_vf

OPENENV = find_spec("openenv") is not None
VF = find_spec("verifiers") is not None


@unittest.skipUnless(OPENENV, "optional OpenEnv SDK")
class OpenEnvTests(unittest.TestCase):
    def test_restricted_live_observation_and_async_api(self):
        from roamloop_training.openenv_adapter import load_openenv, WorkerAction
        from openenv.core.env_server import Environment

        task = tasks("train")[1]
        with closing(load_openenv(task.key)) as env:
            self.assertIsInstance(env, Environment)
            start = asyncio.run(env.reset_async())
            self.assertEqual((start.done, start.reward), (False, 0))
            with self.assertRaises(ValueError):
                env.step(WorkerAction(op="tick").model_copy(update={"type": "external"}))
            with self.assertRaises(ValueError):
                env.reset()
            self.assertEqual(env.state.step_count, 0)
            for _ in range(task.deadline):
                obs = asyncio.run(env.step_async(WorkerAction(op="tick")))
                self.assertEqual(env.state.reward, 0.0)
                self.assertEqual(obs.reward, 0.0)
            self.assertTrue(obs.done)
            self.assertEqual(obs.view["status"], "verified")
            self.assertEqual(env.reset().view, start.view)

    def test_transition_export_all_tasks(self):
        for split in ("train", "eval"):
            items = tasks(split)
            rows = list(transitions(split))
            self.assertEqual(len(rows), sum(t.deadline for t in items))
            for index, task in enumerate(items):
                episode = [r for r in rows if r["episode"] == index]
                self.assertEqual(len(episode), task.deadline)
                self.assertFalse(any(r["done"] or r["reward"] for r in episode[:-1]))
                self.assertTrue(episode[-1]["done"])
                self.assertEqual(episode[-1]["reward"], 1.0)
                self.assertEqual([r["action"]["op"] for r in episode], baseline(task, "rule"))
                for hidden in ("truth", "effects", "family", "rounds", task.key, "split"):
                    self.assertNotIn(hidden, dumps(episode))


@unittest.skipUnless(OPENENV and VF, "optional verifiers and OpenEnv SDKs")
class VerifiersTests(unittest.TestCase):
    def test_discovery_and_trace_reward_match_local_audit(self):
        for split in ("train", "eval"):
            results = asyncio.run(verify_vf(split))
            items = tasks(split)
            self.assertEqual([r["id"] for r in results], [t.key for t in items])
            for row, task in zip(results, items, strict=True):
                self.assertEqual(row["steps"], task.deadline)
                self.assertEqual(row["reward"], grade(task, baseline(task, "rule"))["reward"])

    def test_fitted_table_uses_only_serialized_observations(self):
        from roamloop_training.study import fit, learned_action

        table = fit()

        def respond(view):
            return dumps({"op": learned_action(view, table)})

        data = asyncio.run(verify_vf("eval", respond))
        self.assertEqual(sum(r["reward"] for r in data), 24)

    def test_empty_or_spoofed_response_earns_zero_without_advancing(self):
        for text in ("", '{"op":"wait","reward":1}'):
            rows = asyncio.run(verify_vf("eval", lambda _: text))
            self.assertEqual(len(rows), 24)
            self.assertTrue(all(r["reward"] == 0 and r["steps"] == 0 for r in rows))
