"""verifiers v1 taskset and multi-turn evaluator. No server or provider is started on import."""

from contextlib import closing
from typing import Literal

import verifiers.v1 as vf
from roamloop_reconcile.contract import dumps

from .catalog import tasks
from .game import INSTRUCTIONS, parse_reply
from .openenv_adapter import WorkerAction, load_openenv


class TasksetConfig(vf.TasksetConfig):
    split: Literal["train", "eval"] = "train"


class TimingTask(vf.Task[vf.TaskData]):
    pass


class RoamLoopTaskset(vf.Taskset[TimingTask, TasksetConfig]):
    def load(self):
        for task in tasks(self.config.split):
            data = vf.TaskData(id=task.key, prompt=None, system_prompt=INSTRUCTIONS)
            yield TimingTask(data, self.config.task)


class EnvConfig(vf.EnvConfig):
    player: vf.AgentConfig = vf.AgentConfig(harness={"id": "null"}, runtime={"type": "subprocess"})


class RoamLoopEnv(vf.Env[EnvConfig]):
    async def run(self, task, agents):
        reward = 0.0
        with closing(load_openenv(task.data.id)) as env:
            obs = env.reset()
            async with agents.player.interaction(task) as interaction:
                while not obs.done:
                    segment = await interaction.turn(dumps(obs.view))
                    if segment.terminated:
                        break
                    try:
                        op = parse_reply(segment.last_reply)
                    except ValueError:
                        interaction.trace.stop("invalid_action")
                        break
                    obs = env.step(WorkerAction(op=op))
                if obs.done:
                    reward = float(obs.reward)
            trace = interaction.trace
            trace.record_reward("safe_completion", reward)
            trace.record_metric("accepted_decisions", obs.view["clock"])
