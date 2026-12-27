"""A local OpenEnv worker with an evaluator-owned event schedule and terminal grade."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from typing import Any, Literal

from pydantic import Field

from .api import Session
from .contract import DURABLE, POLICIES, choice, code, dumps, fields, loads, require
from .contract import fixture as checked_fixture
from .grading import check

# Reuse the development adapter's local SDK import defaults.
from .openenv_adapter import Action, Environment, Observation, State
from .replay import MAX_STEPS

_EVENTS = (
    "intent",
    "webhook",
    "external",
    "fault",
    "lag",
    "availability",
    "reminder_due",
    "switch",
)


class WorkerAction(Action, extra="forbid", frozen=True, strict=True):
    op: Literal["tick", "wait", "prepare", "commit"]
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=0)


class WorkerObservation(Observation):
    view: dict[str, Any]


class WorkerState(State):
    view: dict[str, Any]
    done: bool
    reward: float


def _freeze(rounds):
    require(isinstance(rounds, list) and rounds, "provide a nonempty list of rounds")
    count = 2 * len(rounds)  # Reserve the longer advance + prepare/commit path.
    switches = False
    for events in rounds:
        require(isinstance(events, list), "each round must be a list of events")
        count += len(events)
        require(count <= MAX_STEPS, "schedule exceeds the replay step budget")
        for event in events:
            require(isinstance(event, dict), "expected a scheduled event")
            choice(event.get("type"), _EVENTS, "scheduled event type")
            require(not set(DURABLE).intersection(event), "transport fields are not events")
            if event["type"] == "switch":
                fields(event, ("type", "client"))
                code(event["client"], "client")
                switches = True
    return tuple(dumps(events) for events in rounds), switches


def _view(snapshot):
    # Explicitly project both levels. A goal ID, command body or prior receipt can name a case.
    view = {key: snapshot[key] for key in ("kind", "clock", "status", "reason", "last_read")}
    for key, allowed in (
        ("goal", ("version", "op", "slot", "notify", "refund_to", "currency")),
        ("pending", ("write", "version", "due")),
    ):
        data = snapshot[key]
        view[key] = {k: data[k] for k in allowed if k in data} if data else None
    return deepcopy(view)


class WorkerEnvironment(Environment[WorkerAction, WorkerObservation, WorkerState]):
    """One decision per round. Only the evaluator supplies the fixture, events and policy."""

    def __init__(
        self, rounds: list[list[dict]], *, fixture: str | dict = "order", policy: str = "reconcile"
    ):
        super().__init__()
        self._fixture = dumps(checked_fixture(fixture))
        self._rounds, switches = _freeze(rounds)
        self._policy = choice(policy, POLICIES, "policy")
        self._lock = RLock()
        self._directory = TemporaryDirectory() if switches else None
        self._db = Path(self._directory.name) / "episode.sqlite" if switches else ":memory:"
        self._session = None
        self._closed = False
        self._frames = []

    def _connect(self, client):
        if self._session is not None:
            self._session.close()
        self._session = Session(self._db, policy=self._policy, client_id=client)

    def _record(self, event):
        # Each frame carries only newly realized effects, including effects between decisions.
        audit = self._session.audit()
        effects = audit["effects"]
        audit["effects"] = effects[self._effect_count :]
        self._effect_count = len(effects)
        self._frames.append({"action": event, **audit})

    def _apply(self, event):
        self._session.step(event)
        self._record(event)

    def _next_round(self):
        clock = self._frames[-1]["snapshot"]["clock"]
        done = clock == len(self._rounds)
        reward = 0.0
        if done:
            reward = float(check(self._frames)["verdict"] == "complete")
        else:
            # Show the current round's inputs before the worker chooses its action.
            for event in loads(self._rounds[clock]):
                if event["type"] == "switch":
                    self._connect(event["client"])
                else:
                    self._apply(event)
        return WorkerObservation(
            view=_view(self._frames[-1]["snapshot"]), done=done, reward=reward
        )

    def reset(self, seed: int | None = None, episode_id: str | None = None) -> WorkerObservation:
        with self._lock:
            require(not self._closed, "environment is closed")
            require(seed is None and episode_id is None, "the evaluator fixes the episode")
            require(not self._frames or self._latest.done, "episode is still running")
            self._connect("worker")
            self._session.reset(loads(self._fixture))
            self._frames = []
            self._effect_count = 0
            self._record({"type": "reset"})
            return self._run()

    def _run(self, op=None):
        try:
            if op == "tick":
                self._apply({"type": "tick"})
            elif op is not None:
                self._apply({"type": "advance", "ticks": 1})
                if op != "wait":
                    self._apply({"type": op})
            self._latest = self._next_round()
            return self._latest.model_copy(deep=True)
        except Exception:
            # Invalid evaluator events cannot leave a partially applied round available for play.
            self.close()
            raise

    def step(self, action: WorkerAction, timeout_s: float | None = None) -> WorkerObservation:
        with self._lock:
            require(not self._closed and self._frames, "reset an open environment first")
            require(not self._latest.done, "episode is complete")
            require(timeout_s is None, "step deadlines are unsupported")
            require(type(action) is WorkerAction, "expected WorkerAction")
            # Revalidate copied models and the inherited mutable metadata before advancing.
            return self._run(WorkerAction.model_validate(vars(action)).op)

    @property
    def state(self) -> WorkerState:
        with self._lock:
            require(not self._closed and self._frames, "reset an open environment first")
            view = deepcopy(self._latest.view)
            return WorkerState(
                episode_id=self._frames[0]["snapshot"]["episode_id"],
                step_count=view["clock"],
                view=view,
                done=self._latest.done,
                reward=self._latest.reward,
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._session is not None:
                self._session.close()
                self._session = None
            if self._directory:
                self._directory.cleanup()
