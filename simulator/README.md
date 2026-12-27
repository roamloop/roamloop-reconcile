# RoamLoop Reconcile

**An order was cancelled. Why did its parcel still ship?** Run the same changed instruction through three local workers. Watch what the store, warehouse, payment ledger and notification queue actually did.

[中文版](README.zh.md) · [Results](docs/RESULTS.md) · [Protocol notes](docs/BOUNDARIES.md) · [Scenario contract](docs/BLIND.md) · [MCP and OpenEnv](docs/clients.md) · [Restricted worker](docs/worker.md)

## First minute

Run in the extracted directory with Python 3.11 or later. Core commands use only the standard library.

```sh
python3 -m roamloop_reconcile demo order
python3 -m roamloop_reconcile demo merchant-race
python3 -m roamloop_reconcile demo last-inch
```

1. In `order` a new client inherits an unsent dispatch. A customer changes the instruction before release. A version check alone prevents the obsolete shipment.
2. In `merchant-race` the store cancels after a dispatch is prepared. No new customer instruction arrives. The stored version still matches. Reading the store again catches the change.
3. In `last-inch` the store commits its cancellation after that final read. **All three workers release the parcel.** Try the [counterfactual](experiments/study.py) below. The cancellation now reaches the warehouse before release, so the warehouse's own conditional write can refuse the stale request.

```sh
python3 -m experiments.study --emit-case warehouse_first.after_final_read | python3 -m roamloop_reconcile demo -
```

All services are simulations. No order, payment or notification leaves the process. The fault schedules exercise specific mechanisms. They cannot measure real incident rates.

## Try a different failure

```sh
python3 -m roamloop_reconcile demo calendar
python3 -m roamloop_reconcile demo timeout-retry
python3 -m roamloop_reconcile demo confirmation-delay
python3 -m roamloop_reconcile cases
python3 -m roamloop_reconcile bench
```

Try `demo new-uid` to follow A when it becomes A-2 while a second booking stays intact. In `timeout-retry` the payment instrument changes after a simulated interruption. The delay case has a deadline at which the extra read costs the worker a timely confirmation.

## Use your own synthetic trace

```sh
python3 -m roamloop_reconcile compare - <<'JSON'
{"fixture":"order","actions":[
  {"type":"intent","op":"ship","id":"a","version":1},
  {"type":"prepare"},
  {"type":"external","op":"merchant_cancel"},
  {"type":"commit"},
  {"type":"tick","repeat":3},
  {"type":"checkpoint","name":"deadline"}
]}
JSON
```

`compare` returns `runs[policy]`. Each run contains all frames, a list of new effects, checkpoint indices, prefix grades and the final grade. `replay --policy reconcile -` returns just one run. Save synthetic inputs and outputs locally. Use [the examples](roamloop_reconcile/cases/) as fixtures. No real customer payloads are needed.

```python
from roamloop_reconcile.replay import compare, example

for method, run in compare(example("order"))["runs"].items():
    print(method, run["grade"]["verdict"], run["frames"][-1]["truth"]["wms"]["phase"])
```

## Operate it across restarts

Start with a fresh local database. `reset` explicitly replaces the named episode. Read `state` when resuming. Each successful step journals a revision. Send `request_id` for retry deduplication, and `episode_id` plus `expected_revision` for a conditional update.

```sh
python3 -m roamloop_reconcile reset --db example.sqlite order
python3 -m roamloop_reconcile step --db example.sqlite --client-id packing '{"type":"intent","op":"ship","id":"p","version":1}'
python3 -m roamloop_reconcile step --db example.sqlite --client-id packing '{"type":"prepare"}'
python3 -m roamloop_reconcile step --db example.sqlite --client-id service '{"type":"intent","op":"cancel","id":"c","version":2}'
python3 -m roamloop_reconcile step --db example.sqlite --client-id service '{"type":"tick","request_id":"poll-1"}'
python3 -m roamloop_reconcile state --db example.sqlite
```

The interactive controller exposes its latest reads, pending work and the next step. `history` and `audit` are for the evaluator. They show the journal and simulated service truth. The scheduler must explicitly send a `tick`. There is no background polling process.

Install [optional SDKs](docs/clients.md) to run the stdio tools or an OpenEnv session. Use `--orders-only` for a separate buyer view with just `get_order`. [The TypeScript example](examples/handoff.mjs) crosses three processes and checks the resulting payment and notification. The CLI command `wire order` prints a protocol-shaped transcript without making a request.

## Verify

```sh
python3 -m unittest discover -s tests -v
python3 -m experiments.study --check
```

The full study replays 24 public scripts, 10 timing contrasts and 54 retry/handoff conditions with three policies. It compares trace hashes and scores with [the frozen rows](docs/outcomes.csv). Optional SDK tests skip if their imports are unavailable. Source examples and the study are included in the ZIP. The wheel contains the CLI, adapters, engine and built-in scripts.

To test the receipt gap with two independent SQLite files, run `python3 -m experiments.split_commit --pending` from the source directory. A child process exits inside a simulated warehouse write. If the next customer message replaces the queue, the pending stop can be forgotten. Compare the four outcomes or reproduce [the full exit matrix](docs/split.csv) with `python3 -m experiments.split_commit --check`.

One episode models one parcel and one captured charge, or a pair of bookings. Each simulated provider has its own revision and stable request receipts. SQLite stores the episode, including both sides of deliberately split outcomes. This tests local recovery across process death. External transaction guarantees still depend on each provider.

## Independent evaluation

Use [the paired exporter](experiments/blind.py) to run the same normalized cases with randomly assigned labels. The evaluator keeps the assignment file private. The exported frames include provider state and effects, without the policy names or our verdicts. [Input and grading notes](docs/BLIND.md) cover the procedure and unsupported cases. The [restricted OpenEnv worker](docs/worker.md) runs a fixed externally supplied schedule if you want to evaluate timing decisions.

[Apache-2.0](LICENSE) · [Notice](NOTICE)
