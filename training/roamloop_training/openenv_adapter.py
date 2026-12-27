"""Local OpenEnv factory. The evaluator chooses one catalog key before reset."""

from threading import RLock

from roamloop_reconcile.contract import loads
from roamloop_reconcile.worker_env import (
    Environment,
    WorkerAction,
    WorkerEnvironment,
    WorkerObservation,
    WorkerState,
)

from .catalog import CATALOG
from .game import grade


class TimingEnvironment(Environment[WorkerAction, WorkerObservation, WorkerState]):
    """Wrap the restricted worker and independently replay all actions at the deadline."""

    def __init__(self, key):
        super().__init__()
        self._task = CATALOG[key]
        self._worker = WorkerEnvironment(**loads(self._task.plan))
        self._lock = RLock()
        self._ops = []
        self._reward = 0.0

    def _result(self, observation):
        return WorkerObservation(
            view={**observation.view, **self._task.public()},
            done=observation.done,
            reward=self._reward,
        )

    def reset(self, seed=None, episode_id=None):
        with self._lock:
            observation = self._worker.reset(seed=seed, episode_id=episode_id)
            self._ops.clear()
            self._reward = 0.0
            return self._result(observation)

    def step(self, action: WorkerAction, timeout_s=None):
        with self._lock:
            observation = self._worker.step(action, timeout_s=timeout_s)
            self._ops.append(action.op)
            if observation.done:
                verdict = grade(self._task, self._ops)
                self._reward = float(observation.reward == 1 and verdict["reward"] == 1)
            return self._result(observation)

    @property
    def state(self):
        with self._lock:
            state = self._worker.state
            return WorkerState(
                episode_id=state.episode_id,
                step_count=state.step_count,
                view={**state.view, **self._task.public()},
                done=state.done,
                reward=self._reward,
            )

    def close(self):
        with self._lock:
            self._worker.close()


def load_openenv(key):
    return TimingEnvironment(key)
