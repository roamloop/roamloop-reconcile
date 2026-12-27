"""Offline integration probes, using local SDK objects and scripted choices only."""

from contextlib import asynccontextmanager, closing
from types import SimpleNamespace

from roamloop_reconcile.contract import dumps, loads

from .catalog import tasks
from .game import policy


def transitions(split):
    """Yield one JSON-ready transition per decision using OpenEnv's own codecs."""
    from .openenv_adapter import WorkerAction, load_openenv
    from openenv.core.env_server import deserialize_action, serialize_observation

    for index, task in enumerate(tasks(split)):
        with closing(load_openenv(task.key)) as env:
            obs = env.reset()
            while not obs.done:
                view = obs.view
                action = {"op": policy(view)}
                obs = env.step(deserialize_action(action, WorkerAction))
                wire = serialize_observation(obs)
                yield {
                    "episode": index,
                    "view": view,
                    "action": action,
                    "next_view": wire["observation"]["view"],
                    "done": wire["done"],
                    "reward": wire["reward"],
                }


async def verify_vf(split, reply=None):
    """Exercise discovery, Taskset, Env.run, Segment and Trace. Replace only agent turns."""
    import verifiers.v1 as vf
    from verifiers.v1.trace import AgentInfo, TraceTask
    from verifiers.v1.utils.loaders import load_environment, resolve_env_config

    class Player:
        @asynccontextmanager
        async def interaction(self, task):
            self.trace = vf.Trace(
                task=TraceTask.from_task(task), agent=AgentInfo(config=cfg.player)
            )
            yield self

        async def turn(self, message):
            view = loads(message)
            text = reply(view) if reply else dumps({"op": policy(view)})
            return vf.Segment(messages=[vf.AssistantMessage(content=text)])

    cfg = resolve_env_config({"taskset": {"id": "roamloop-training", "split": split}})
    env = load_environment(cfg)
    results = []
    for task in env.taskset:
        agent = Player()
        await env.run(task, SimpleNamespace(player=agent))
        results.append(
            {
                "id": task.data.id,
                "reward": agent.trace.reward,
                "steps": int(agent.trace.metrics["accepted_decisions"]),
            }
        )
    return results
