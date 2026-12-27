"""verifiers v1 plugin for evidence-backed release decisions."""

from contextlib import closing
from typing import Literal

import verifiers.v1 as vf
from roamloop_reconcile.contract import dumps, loads

from .core import cases
from .openenv_adapter import EvidenceEnvironment, EvidenceAction

PROMPT = """Audit parcels A, B and C. Reply with one JSON object per turn.
Read using {"op":"read","line":"A","source":"invoice"}. Each read costs one of eight
lookups and 0.05 points on success. Every verdict needs the invoice. Use its route
(stock or carrier) and read payment only for prepaid terms. A missing irrelevant source
proves nothing. Escalate duplicate invoice copies, wrong invoice units, another SKU in
stock, any shipped units or payment above due. Escalation needs the offending record.
Review under-reservation, absent booking or underpayment. Otherwise clear. Review and
clear require every applicable record. Escalation takes priority. Make one final submission
such as {"op":"submit","verdicts":{"A":"review","B":"clear","C":"escalate"}}.
Unsupported or wrong verdicts, exceeding the budget and stopping early score zero."""


class EvidenceConfig(vf.TasksetConfig):
    split: Literal["train", "eval"] = "train"


class EvidenceTask(vf.Task[vf.TaskData]):
    pass


class EvidenceTaskset(vf.Taskset[EvidenceTask, EvidenceConfig]):
    def load(self):
        for case in cases(self.config.split):
            yield EvidenceTask(
                vf.TaskData(id=case.key, prompt=None, system_prompt=PROMPT), self.config.task
            )


class EnvConfig(vf.EnvConfig):
    player: vf.AgentConfig = vf.AgentConfig(harness={"id": "null"}, runtime={"type": "subprocess"})


class EvidenceEnv(vf.Env[EnvConfig]):
    async def run(self, task, agents):
        with closing(EvidenceEnvironment(task.data.id)) as env:
            obs = env.reset()
            async with agents.player.interaction(task) as interaction:
                while not obs.done:
                    reply = await interaction.turn(dumps(obs.view))
                    if reply.terminated:
                        break
                    try:
                        text = reply.last_reply
                        if not text or len(text) > 320:
                            raise ValueError("invalid response")
                        obs = env.step(EvidenceAction.model_validate(loads(text)))
                    except ValueError:
                        interaction.trace.stop("invalid_action")
                        break
            interaction.trace.record_reward("evidence", float(obs.reward) if obs.done else 0.0)
            interaction.trace.record_metric("decisions", env.state.step_count)
