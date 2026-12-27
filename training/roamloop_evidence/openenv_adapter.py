"""In-process OpenEnv sessions for the multi-parcel evidence exercise."""

from threading import RLock
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field
from roamloop_reconcile.openenv_adapter import Action, Environment, Observation, State

from .core import CATALOG, Episode


class EvidenceAction(Action, extra="forbid", strict=True, frozen=True):
    op: Literal["read", "submit", "stop"]
    line: Literal["A", "B", "C"] | None = None
    source: Literal["invoice", "stock", "carrier", "payment"] | None = None
    verdicts: dict[str, Literal["clear", "review", "escalate"]] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=0)


class EvidenceObservation(Observation):
    view: dict[str, Any]


class EvidenceState(State):
    view: dict[str, Any]
    done: bool
    reward: float


class EvidenceEnvironment(Environment[EvidenceAction, EvidenceObservation, EvidenceState]):
    def __init__(self, key):
        super().__init__()
        self._key = CATALOG[key].key
        self._lock = RLock()
        self._episode = None
        self._closed = False

    def reset(self, seed=None, episode_id=None):
        with self._lock:
            if self._closed or seed is not None or episode_id is not None:
                raise ValueError("fixed scenario or closed environment")
            if self._episode is not None and not self._episode.done:
                raise ValueError("incomplete episode")
            self._episode = Episode(self._key)
            self._eid = uuid4().hex
            return EvidenceObservation(view=self._episode.view(), done=False, reward=0.0)

    def step(self, action: EvidenceAction, timeout_s=None):
        with self._lock:
            if (
                self._episode is None
                or type(action) is not EvidenceAction
                or timeout_s is not None
            ):
                raise ValueError("expected an active episode and one EvidenceAction")
            payload = EvidenceAction.model_validate(vars(action)).model_dump(
                exclude={"metadata"}, exclude_none=True
            )
            episode = self._episode
            view = episode.step(payload)
            return EvidenceObservation(view=view, done=episode.done, reward=episode.reward)

    @property
    def state(self):
        with self._lock:
            episode = self._episode
            if episode is None:
                raise ValueError("no episode")
            return EvidenceState(
                view=episode.view(),
                step_count=episode.steps,
                episode_id=self._eid,
                done=episode.done,
                reward=episode.reward,
            )

    def close(self):
        with self._lock:
            self._closed = True
            self._episode = None
