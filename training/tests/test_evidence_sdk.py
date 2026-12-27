import asyncio
from contextlib import asynccontextmanager, closing
from importlib.util import find_spec
from types import SimpleNamespace
import unittest

from roamloop_evidence.core import cases
from roamloop_evidence.policies import decision
from roamloop_reconcile.contract import dumps, loads


@unittest.skipUnless(find_spec("openenv"), "requires the training SDKs")
class EvidenceSDKTests(unittest.TestCase):
    def test_openenv_codec_and_close(self):
        from roamloop_evidence.openenv_adapter import EvidenceAction, EvidenceEnvironment
        from openenv.core.env_server import Environment, deserialize_action, serialize_observation

        for case in cases("eval"):
            with closing(EvidenceEnvironment(case.key)) as env:
                self.assertIsInstance(env, Environment)
                obs = env.reset()
                with self.assertRaises(ValueError):
                    env.reset()
                with self.assertRaises(ValueError):
                    env.step(EvidenceAction(op="stop").model_copy(update={"score": 1}))
                while not obs.done:
                    view = serialize_observation(obs)["observation"]["view"]
                    self.assertNotIn("targets", view)
                    obs = env.step(deserialize_action(decision(view), EvidenceAction))
                self.assertGreater(obs.reward, 0)
                self.assertEqual(env.state.step_count, 9 - obs.view["remaining"])
                self.assertEqual(env.state.reward, obs.reward)
            with self.assertRaises(ValueError):
                _ = env.state

    @unittest.skipUnless(find_spec("verifiers"), "requires verifiers")
    def test_verifiers_trace_rewards(self):
        import verifiers.v1 as vf
        from verifiers.v1.trace import TraceTask, AgentInfo
        from verifiers.v1.utils.loaders import resolve_env_config, load_environment

        config = resolve_env_config({"taskset": {"id": "roamloop-evidence", "split": "eval"}})
        env = load_environment(config)

        class Script:
            @asynccontextmanager
            async def interaction(self, task):
                self.trace = vf.Trace(
                    task=TraceTask.from_task(task), agent=AgentInfo(config=config.player)
                )
                yield self

            async def turn(self, text):
                reply = dumps(decision(loads(text), self.name))
                return vf.Segment(messages=[vf.AssistantMessage(content=reply)])

        async def run(name):
            script = Script()
            script.name = name
            rewards = []
            for task in env.taskset:
                await env.run(task, SimpleNamespace(player=script))
                rewards.append(script.trace.reward)
            return rewards

        self.assertEqual(asyncio.run(run("always_clear")), [0.0] * 24)
        self.assertAlmostEqual(sum(asyncio.run(run("adaptive"))), 24 * 0.63125)
