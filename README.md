# RoamLoop Reconcile

**The shop cancelled four units. Did both boxes stop?**

Run these commands from the checkout. Python 3.11 or later is enough. The examples create temporary records and use only loopback HTTP.

```sh
(cd service && python3 -B -m roamloop_http demo --case split)
(cd service && python3 -B -m roamloop_http demo --case clear)
```

Look at `completed_seen` in the first result. The warehouse returned `Completed` for shipment 12. In the second, the lines and units agree and both shipments show `Cancelled`. Try `swap` next. The total still adds up but the wrong units are in one box.

[中文](README.zh.md) · [HTTP and MCP](service/docs/CONTRACT.md) · [Deployment trial](service/docs/OPERATIONS.md) · [Apache 2.0](LICENSE)

## Where to start

| Question | Run from | What it does |
| --- | --- | --- |
| Can support report a full cancellation? | [service](service/README.md) | Journals signed webhooks, reads Shopify and ShipBob twice, and serves three read-only MCP tools. No order writes. |
| What happens when a cancellation arrives during dispatch? | [simulator](simulator/README.md) | Replays competing workers against synthetic stores, warehouse, payments and notifications. Includes the original 0.1.0 scenarios and results. |
| What must an agent read before deciding? | [training](training/EVIDENCE.md) | Three parcels, twelve possible records, eight reads. Pairs have identical opening observations but require different outcomes. Includes OpenEnv and verifiers adapters. |

For the last moment a cancellation can arrive, run `(cd simulator && python3 -B -m roamloop_reconcile demo last-inch)`. The simulated warehouse can commit after the last read. Reconciliation detects that conflict on a later tick. Blocking dispatch at that point requires a warehouse-side interlock.

## Check the release

```sh
python3 -B verify.py --hashes
```

The standard library checks include real process restarts, signature handling and local HTTP. SDK tests are optional. Install the pinned [simulator extras](simulator/requirements-sdk.txt) and [ingress packages](service/requirements-ingress.txt) in one Python 3.11 environment. Install the [training extras](training/requirements-sdk.txt) in another. The two OpenEnv generations use different dependencies. From the checkout, run

```sh
python3 -B verify.py --hashes --sdk-python .runtime/bin/python --training-python .training/bin/python
```

This 0.2.0 source candidate includes synthetic data only. The readback result concerns the current generation of one order under an independently supplied allocation. The service has been tested against local provider doubles. No live merchant, public endpoint or payment processor is needed for the examples.
