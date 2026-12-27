# RoamLoop Reconcile

[中文](README.zh.md) · [Try the order check](https://roamloop.github.io/orders/?lang=en#en) · [HTTP and MCP](service/docs/CONTRACT.md) · [Deployment](service/docs/OPERATIONS.md)

**The shop cancelled four units. Did both boxes stop?** The shop and warehouse can agree on the total and disagree on what went into each box.

From the repository root with Python 3.11 or newer, run the local HTTP example. It uses synthetic orders and loopback servers. No accounts or keys.

```sh
(cd service && python3 -B -m roamloop_http demo --case swap)
```

The same total passes a count check. Look at `shipments[].items` to see what changed. Run `split` to see a warehouse completion and `clear` for a positive control.

[Try eight cancellation decisions](https://roamloop.github.io/release-test/index.html#en) or open [the offline file](acceptance/index.html). The six-item exercise uses a separate split from the four-item HTTP demo. For a first independent review, skip the walkthrough and [record decisions without seeing the key](acceptance/README.md#collect-decisions-before-revealing-results).

### Compare releases even when the score stays flat

[Both scored 7/8](https://roamloop.github.io/release-test/index.html?view=versions#en). The revised synthetic rule fixes one timestamp check and overlooks a second parcel marked Completed. Run `python3 -IB acceptance/release.py --demo` to inspect `new_clear_conflicts`. Exit 1 is intentional. [Compare your own two passes](acceptance/README.md#compare-releases).

## Pick one question

| If you need to know… | Start here |
|---|---|
| Was a ship date recorded after cancellation? | Download [one offline HTML file](scan/index.html). Open it locally. Select two approved exports, or start with six synthetic examples. [Field mapping and CLI](scan/README.md). |
| Would our support workflow tell the customer the right thing? | [Eight handoff cases](acceptance/README.md). Record your decisions before comparing. Your workflow can read the same cases as JSON. |
| Can an agent read current evidence? | [Webhook and worker](service/README.md) journal receipts in SQLite, compare two Shopify and ShipBob reads, and expose three [read-only MCP tools](service/docs/OPERATIONS.md). |
| Where can reconciliation still fail? | In `(cd simulator && python3 -B -m roamloop_reconcile demo last-inch)` all three strategies miss a change after the last read. The warehouse needs to check at dispatch to prevent that race. |
| What should an agent ask for next? | [Three parcels, eight reads](training/EVIDENCE.md) and [RoamLoop Lab](https://github.com/roamloop/roamloop-lab). |

### Test your current process

Prepare a fresh folder outside the repository. Share only the generated synthetic cards and worksheet with your reviewer.

```sh
python3 -IB acceptance/run.py --prepare ../handoff-round
```

Follow the [record and compare steps](acceptance/README.md). A disagreement is a prompt to inspect the evidence. A warehouse that cancels first can trigger a conservative review. Use a fresh case if your reviewer already knows the answers.

### What the service knows

The HTTP service compares one store and channel against an independently maintained unit map. It observes full cancellation within that scope. A successful receipt means the check was queued. A past result can expire. A one-time CSV screen cannot grant live clearance.

The service performs **no order writes, refunds or customer notifications**. A caller must act on its response. A warehouse can change after the last read. See [Shopify cancellation requests](https://help.shopify.com/en/manual/fulfillment/fulfilling-orders/app-fulfillment) and [ShipBob shipment states](https://developer.shipbob.com/2026-07/status-reference). The bundled replay exercises mock endpoints. It provides no estimate of a merchant's incident rate or savings.

## Is an extra check worthwhile?

In [eight synthetic cancellations](scan/study/README.md), a spreadsheet-style comparison found the same three later dates. Test your incumbent process before adding another tool. [Freeze and compare decisions](scan/PILOT.md) without uploading either export. The [local Agent Skill](skills/parcel-review/SKILL.md) documents the read-only workflow.

## Offline verification

```sh
python3 -B verify.py --hashes
python3 -IB acceptance/test.py
python3 -IB scan/build.py --check
node --test scan/*.test.mjs
```

The last command needs Node.js 22+. Python's optional SDK integrations require [separate environments](README.zh.md). [Contribute a synthetic case](CONTRIBUTING.md) · [Apache-2.0](LICENSE).
