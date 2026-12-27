"""OpenEnv Python environment over a local, explicitly reset Reconcile session."""

import os
from typing import Any

# OpenEnv imports FastMCP and Gradio even for local Python environments.
os.environ.setdefault("FASTMCP_ENV_FILE", os.devnull)
os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from openenv.core.env_server import Action, Environment, Observation, State

from .api import Session


class ReconcileAction(Action):
    payload: dict[str, Any]


class ReconcileObservation(Observation):
    snapshot: dict[str, Any]


class ReconcileState(State):
    snapshot: dict[str, Any]


def _observe(snapshot: dict) -> ReconcileObservation:
    return ReconcileObservation(
        snapshot=snapshot, reward=snapshot["reward"], done=snapshot["done"]
    )


class ReconcileEnvironment(Environment[ReconcileAction, ReconcileObservation, ReconcileState]):
    """Keep the core's episode ID and expose its complete snapshot on every read."""

    def __init__(
        self,
        db: str = ":memory:",
        name: str = "demo",
        policy: str = "reconcile",
        client_id: str = "openenv",
    ):
        super().__init__()
        self._session = Session(db=db, name=name, policy=policy, client_id=client_id)

    def reset(
        self,
        seed: int | None = None,
        episode_id: str | None = None,
        *,
        fixture: str | dict = "order",
    ) -> ReconcileObservation:
        """Fixtures are deterministic. Only the core allocates episode identifiers."""
        if seed is not None and (type(seed) is not int or seed < 0):
            raise ValueError("Use a nonnegative integer seed or specify fixture by name.")
        if episode_id is not None:
            raise ValueError("Custom episode_id is unsupported. Read state to resume.")
        return _observe(self._session.reset(fixture))

    def step(
        self, action: ReconcileAction, timeout_s: float | None = None
    ) -> ReconcileObservation:
        if timeout_s is not None:
            raise ValueError("Local steps do not support deadlines.")
        if not isinstance(action, ReconcileAction):
            raise TypeError("Expected ReconcileAction(payload=...).")
        return _observe(self._session.step(action.payload))

    @property
    def state(self) -> ReconcileState:
        snapshot = self._session.state()
        return ReconcileState(
            snapshot=snapshot,
            episode_id=snapshot["episode_id"],
            step_count=snapshot["step_count"],
        )

    def close(self) -> None:
        self._session.close()
