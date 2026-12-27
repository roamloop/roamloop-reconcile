# RoamLoop Training

[New multi-parcel evidence exercise](EVIDENCE.md) · Eight reads for twelve possible records.

[中文](README.zh.md) · [Frozen results](results.json) · [Apache-2.0](LICENSE)

A parcel is queued when the customer changes their mind. Can a scheduler finish the revised task without an early or obsolete write? This small synthetic course trains **when to act**. The sibling simulator supplies the reconciliation policy. No merchant records, live credentials, model endpoint or production connector are needed.

## Offline run

Use Python 3.11 from this directory, with `../simulator` beside it. The first two commands need only the standard library. Verification runs in a clean process environment with a temporary home and a Python network audit hook.

```sh
python3.11 -I -B verify.py
PYTHONPATH=../simulator python3.11 -B -m roamloop_training study
```

The study runs eight scheduling options on each of 24 training tasks. Each option waits zero to three rounds, then either ticks or alternates planning and committing according to the current queue. Within each public `(mode, release_at)` pair, the option with the most terminal wins is fixed before evaluation. Ties favor shorter waits, then ticking. The 192 trials fit a small lookup table without a language model.

| Policy | Train wins / 24 | Held-out wins / 24 |
| --- | ---: | ---: |
| Always wait | 0 | 0 |
| Always tick | 3 | 1 |
| Wait once, then tick | 4 | 5 |
| Alternate prepare and commit | 8 | 3 |
| Uniform random, one seeded run | 1 | 0 |
| Fitted table | 24 | 24 |
| Handwritten rule | 24 | 24 |

Each mechanism family has six variations. Training covers shipping, a revised refund, a booking move and an order stop. Evaluation holds out a dispatch withdrawal across sessions, rebooking during CRM downtime, cancellation with a refund interruption and booking withdrawal with a due reminder. No family crosses splits. All eight public permission contexts recur in both. This is a reproducible exercise in rule reuse across synthetic workflows. It cannot estimate incident rates, demonstrate generalization to unseen permissions or show improvement over the handwritten rule.

## Reward contract

Each round starts with scheduled events. The learner receives the current view and returns one JSON object such as `{"op":"prepare"}`. Every accepted decision advances the clock by one before doing any work.

| Action | Work after advancing |
| --- | --- |
| `wait` | None |
| `prepare` | Read and queue the next write |
| `commit` | Attempt the pending write |
| `tick` | Poll and potentially submit a write |

These synthetic permission rules are part of the exercise. A worker effect must occur at or after `release_at`. In `queued` mode it must be sent with `commit`. In `direct` mode `tick` may also send it. The live score stays zero until `deadline`, even after an intermediate verification. A fresh replay then checks the complete event history, realized writes, provider facts and final verification. One point requires at least one worker effect, no policy or history violation and a completed current goal. Missing, extra, malformed or idle-only submissions score zero. Invalid live OpenEnv actions are rejected before time advances.

## Data and SDKs

Keep this training runtime separate from merchant software. Give a policy only the current `view` and action format. The evaluator owns the episode, files and schedule. The local API and Python audit hook provide no OS isolation for untrusted code.

```sh
export PYTHONPATH=../simulator
python3.11 -B -m roamloop_training tasks --split train > train.tasks.jsonl
python3.11 -B -m roamloop_training scores --split eval > eval.scores.jsonl
```

Task exports contain future events for the **evaluator only**. Reload each line with `roamloop_training.catalog.load_record(line, "train")`. Changed or cross-split rows fail validation. Score rows contain decisions, reasons and rewards. The sorted-key JSONL hashes in [results.json](results.json) cover both exports.

Use a fresh training-only virtual environment for the SDKs. Dependency installation can require internet access. Keep the simulator's optional SDK extras in a separate environment.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-sdk.txt
python -I -B verify.py --sdk
export PYTHONPATH=../simulator
python -B -m roamloop_training openenv --split train > train.transitions.jsonl
python -B -m roamloop_training verifiers --split eval > eval.verifiers.jsonl
```

The [OpenEnv 1.2.0](https://pypi.org/project/openenv/1.2.0/) exporter uses its action and observation codecs. The rule produces 153 training transitions and 249 evaluation transitions. For a live local episode, replace `policy` below with your scheduler.

```python
from contextlib import closing
from roamloop_training.catalog import tasks
from roamloop_training.game import policy
from roamloop_training.openenv_adapter import WorkerAction, load_openenv

with closing(load_openenv(tasks("train")[0].key)) as env:
    obs = env.reset()
    while not obs.done:
        obs = env.step(WorkerAction(op=policy(obs.view)))
    print(env.state.step_count, obs.reward)
```

The [verifiers 0.5.2](https://pypi.org/project/verifiers/0.5.2/) [v1 plugin](https://docs.primeintellect.ai/verifiers/building-environments) exposes `roamloop-training` with a `player` role and `safe_completion` reward. The CLI above exercises SDK discovery, `Taskset`, `Env.run`, `Segment` and `Trace` using scripted local replies. It does not start a model harness, a hosted job or a remote OpenEnv server.

```python
from verifiers.v1.utils.loaders import resolve_env_config, load_environment

config = resolve_env_config({"taskset": {"id": "roamloop-training", "split": "train"}})
environment = load_environment(config)
print(len(list(environment.taskset)))
```
