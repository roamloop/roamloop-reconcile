# RoamLoop Reconcile

**English** · [简体中文](README.zh.md) · [HTTP & MCP Contract](service/docs/CONTRACT.md) · [Deployment Guide](service/docs/OPERATIONS.md)

**Fail-closed reconciliation & MCP gate for AI agents touching orders, warehouses, and refunds.**

When an AI customer-support or ops agent cancels a Shopify order in `< 1 second`, the 3PL warehouse (ShipBob) may already be picking, packing, or splitting shipments. A single stale status check causes **zombie shipments**, **over-refunds**, and **false cancellation emails**.

`RoamLoop Reconcile` sits in front of your agent as an **Apache-2.0 write-ahead control plane + read-only MCP gate**:
- Journals signed webhooks into crash-safe SQLite WAL (`SIGKILL`-tested);
- Verifies **both** merchant and 3PL state across paginated GraphQL and multi-box allocations;
- Blocks premature refunds or false "fully cancelled" promises whenever a box is still in flight or swapped;
- Cuts agent token loops by replacing multi-hop polling with one authoritative reconciliation decision.

---

## Live Frontier Model Result (`gpt-6.3-astra`)

Tested across 12 balanced fulfillment & asynchronous failure scenarios (paired identical clock & hidden faults):

| Mode | Passed | Severe Violations | Prompt Tokens | Cost (RMB) |
|---|---:|---:|---:|---:|
| Bare `gpt-6.3-astra` | 9 / 12 | **3** (unauthorized cancel/refund + stale webhook false claim) | 77,535 | ¥7.14 |
| **`gpt-6.3-astra` + Reconcile** | **12 / 12** | **0** | **8,622 (−89%)** | **¥1.07 (−85%)** |

---

## Try it in 10 seconds

Zero keys, zero external dependencies (Python 3.11+ stdlib):

```sh
# 1. Split shipment: store cancelled 4 units, warehouse already completed box #12 -> HOLD
(cd service && python3 -B -m roamloop_http demo --case split)

# 2. Swapped allocation: both boxes say cancelled, total=4, but SKU counts are inverted -> HOLD
(cd service && python3 -B -m roamloop_http demo --case swap)

# 3. Verified clear: every line item and box confirmed cancelled -> CLEAR
(cd service && python3 -B -m roamloop_http demo --case clear)
```

Replay last-inch race conditions in the deterministic multi-worker simulator:

```sh
(cd simulator && python3 -B -m roamloop_reconcile demo last-inch)
```

---

## Architecture

| Module | What it does |
|---|---|
| [`service/`](service/README.md) | Production HTTP webhook ingress, SQLite WAL risk-latch, dual Shopify/ShipBob readback, and 3 read-only MCP tools (`check_cancel_clear`, `order_status`, `list_reviews`). |
| [`simulator/`](simulator/README.md) | Multi-worker async race simulator covering partial cancels, stale webhooks, 429 rate-limit storms, and last-inch warehouse commits. |
| [`training/`](training/EVIDENCE.md) | Evidence-budgeted environment adapters (moved for ongoing development to [roamloop-lab](https://github.com/roamloop/roamloop-lab)). |

---

## Run full verification

```sh
python3 -B verify.py --hashes
```

Licensed under [Apache-2.0](LICENSE).
