# Can support confirm both parcels were cancelled?

Eight synthetic handoff cases for a Shopify and ShipBob implementation review. Compare a team’s decisions with the bundled readback service. Every case starts fresh. Run from the repository root with Python 3.11 or newer. Everything runs offline with the standard library. [中文](README.zh.md)

## Compare one case at a time

[Open the walkthrough](index.html#en) in a browser. Review eight independent cases, mark any you want to test next time and download a checklist. The JSON export contains the deck version and your labels. It contains no timestamps or free text. The page includes its answer key. A team member doing the independent first pass below should skip the walkthrough until their choices are recorded.

```sh
python3 -IB acceptance/desk.py --check
python3 -IB acceptance/desk.py --compare handoff.json
```

The first command runs the worker on synthetic replies and checks that the page can be regenerated exactly. The second compares your local labels with fresh runs of the worker. It does not assess a live workflow. Regenerate the page with `python3 -IB acceptance/desk.py --build` after an intentional change. Review both languages if any fixture changes.

## Collect decisions before revealing results

Start here for a first review. Choose a new directory outside the source tree.

```sh
python3 -IB acceptance/run.py --prepare ../handoff-round
```

Give the reviewer only the three generated files. Keep the original worksheet and cards. The worksheet shows the independent allocation and the order, line and parcel facts. The cards contain the same synthetic records as JSON. Card order is shuffled. No answer key is included.

1. Open `READ_FIRST.md`. Decide what the existing process would tell support for each card. A workflow can consume `cards.json` instead. Never paste customer data, logs, credentials or commentary.
2. Edit only `choices.json`. Set `method` to `"manual"` or `"workflow"` and replace each remaining `null` with a quoted decision below. Use `"no_result"` when the workflow cannot evaluate a case.
3. Validate and save the first command’s digest before revealing results with the second. Use a new output filename on repeat runs.

```sh
python3 -IB acceptance/run.py --record ../handoff-round
python3 -IB acceptance/run.py --compare ../handoff-round > first-comparison.json
```

| Decision | What support can infer from this observation |
|---|---|
| `evidence_clear` | The visible records support a full cancellation within the agreed mapping at this check. |
| `review` | Withhold confirmation. Recheck the evidence or hand the case to a person. |
| `observe` | Routine observation. There is no confirmed cancellation to announce. |
| `no_result` | Reviewer only. The case was unavailable. Count it separately. |

No decision authorizes a release, cancellation, refund or message. A match is agreement, with no guarantee of physical stop or delivery. The service has no knowledge of items absent from both the independent mapping and all provider replies.

## Run locally without a reviewer

These commands reveal outcomes. Run them after recording an independent first pass.

```sh
python3 -IB acceptance/run.py
python3 -IB acceptance/run.py --rehearse
python3 -IB acceptance/test.py
```

The first command runs the [service](../service/docs/CONTRACT.md). The second compares it with a local example rule that checks fulfillment identity and units, visible statuses, holds, changes across reads, per-box totals and per-product inventory totals. It omits cross-provider time ordering and quantities **by product within each box**. This is an illustrative rule, with no measured vendor performance. Examine both directions of disagreement. A time discrepancy can add unnecessary reviews even when the warehouse correctly cancelled first.

### Read the report

- The JSON schema is `roamloop.cancel-handoff.v1.report`. Modes are `local`, `rehearsal` and `self_reported`. The latter records the stated method. No mode verifies external execution. The `packet` and `choices_digest` values identify the shuffled inputs and recorded answers. Retain both to detect accidental changes. They cannot attest timing, independence or identity.
- Inspect each `results` entry for final `decision`, attempt history, earlier completion evidence, missing IDs and per-box quantity differences. A retry repeats the final available pair on a virtual clock. Repeated reads of the same synthetic data add no independent evidence.
- A comparison counts `same`, `different` and `unavailable`. For every difference, ask which observable fact would change sign-off, which person would verify it, and whether it creates extra review. No accuracy, incident rate or money saved can be inferred.
- Exit 0 means the requested operation completed, including comparisons with disagreements. Invalid packets or incomplete choices return 2. Use a fresh folder if a file was altered. The runner accepts only its own fixed synthetic deck.

### Scope of the replay

The runner injects an event into a temporary fixture inbox and passes synthetic replies to the actual store and warehouse parsers. It uses the service’s SQLite worker, evidence checks, retry policy and read-only generation check. No web server, API request, token, live webhook validation or physical fulfillment operation runs.

A `native_request` card models a request against one fulfillment order. [ShipBob’s native Shopify documentation](https://support.shipbob.com/s/article/Shopify-Features-Capabilities) describes a whole-order decision and a status update on the requested fulfillment order. The `shipment_api` cards exercise [separate parcel outcomes](https://developer.shipbob.com/api/orders/batch-cancel-shipments). The [status reference](https://developer.shipbob.com/2026-07/status-reference) permits a mixed order status and includes awaiting carrier pickup under Completed. Contradictory snapshots are synthetic stress inputs. The suite makes no claim about the frequency of any pathway.

## Compare releases

A candidate can fix one case and lose another without changing the total. The following deliberately faulty rule first checks the warehouse timestamp and then reads only one parcel status. Compare it with an earlier rule that checks both statuses and ignores the timestamp. Both use the same independent allocation. The eight cases and both connector rules are synthetic.

```sh
python3 -IB acceptance/release.py --demo
```

Expect exit 1. Both decisions match the worker on seven cases. The candidate agrees on `warehouse_first` and newly confirms `one_completed`. The latter leaves a second parcel marked Completed unresolved.

To track a connector change, run the independent exercise twice, in distinct new directories, with the same method. Keep both worksheets and choices intact. Name releases privately outside the folders. The following command also accepts two JSON files from the walkthrough in place of the two folders.

```sh
python3 -IB acceptance/release.py --before ../previous --after ../candidate --export ../labels
```

The runner recomputes the same worker reference for both submissions. It joins shuffled cases by their validated contents, ignoring card numbers. A new, changed or missing fixture requires a new baseline. Keep the same source version for the comparison.

| Exit | Meaning |
|---|---|
| 0 | All current observations agree, or the single previously accepted timing exception is unchanged. |
| 1 | At least one unresolved difference. Inspect all of `review` even if the other metrics look better. |
| 2 | Wrong scope, version, file or output directory. |
| 3 | Missing observations with no other unresolved difference. |

If your team has already accepted a warehouse-first completion, inspect `prior_warehouse_first_key`. Only when this key is present and the earlier timing exception is explicitly approved can you append `--accept-warehouse-first KEY`. This records an unchanged exception in `variances`. The key binds the original method, choices and deck. It cannot suppress a new mismatch or any other case. It does not verify the identity of an approver. Exit 0 compares evidence only and never authorizes shipment.

The optional new export folder contains the neutral worker contract and two arrays of labels. Compare them with [the standalone RoamLoop skill](https://github.com/roamloop/roamloop/tree/main/skills/roamloop) using `node scripts/compare.mjs ../labels/case.v1.json ../labels/before.json ../labels/after.json` with paths relative to the skill directory. That tool reports raw differences without business exceptions. An unavailable decision stays missing.
