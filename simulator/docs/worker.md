# Restricted OpenEnv worker

Use this mode to evaluate **when to prepare, commit or wait**. The evaluator fixes the core policy, fixture and sequence of event batches. The worker controls scheduling only. Use the [development adapters](clients.md) for interactive scenario editing.

Install the [optional SDKs](clients.md#install-and-test) and run this example from the project root. Only the evaluator builds the environment. Pass the policy under test a serialized observation and accept one validated action per round.

```python
from contextlib import closing
from roamloop_reconcile.worker_env import WorkerAction, WorkerEnvironment

ship = {"type": "intent", "version": 1, "id": "dispatch", "op": "ship"}
stop = {"type": "intent", "version": 2, "id": "stop", "op": "cancel"}
handoff = {"type": "switch", "client": "desk2"}
rounds = [[ship], [handoff, stop], [], [], [], [], []]

with closing(WorkerEnvironment(rounds, fixture="order")) as env:
    obs = env.reset()
    for op in ["prepare", "commit"] + ["tick"] * 5:
        obs = env.step(WorkerAction(op=op))
    print(env.state.step_count, obs.done, obs.reward)
```

Expected output is `7 True 1.0`. The new client receives the cancellation before committing. The default `reconcile` policy discards the queued shipment.

## Timing and scoring

Reset presents the first batch at clock zero. Each accepted action advances time by one and presents the next batch before the next decision. The last action ends the episode. Invalid actions and extra fields fail before time advances.

| Worker action | Work in one round |
| --- | --- |
| `tick` | Advance, poll and submit at most one write |
| `prepare` | Advance and plan without submitting |
| `commit` | Advance and attempt the queued write |
| `wait` | Advance only |

The evaluator may schedule `intent`, `webhook`, `external`, `availability`, `lag`, `fault`, `reminder_due` and `switch`. A switch reopens the same temporary SQLite file in a new session. The replay budget allows at most 512 events counting two reserved steps per round plus scheduled events. Reset is blocked during play. After completion it starts the same frozen schedule again.

A current `verified` status can precede a later correction. Reward stays zero until the final round, then equals one only when `grading.check` returns `complete` over the full event history. An obsolete write still counts if a later repair reaches the right final state.

The observation and state expose a filtered view. This is a local Python API with no process isolation. Keep the environment and its private records in trusted evaluator code. Never give untrusted Python code access to the instance.

Run the integration tests with `python -m unittest discover -s tests -p test_worker_env.py -v`.
