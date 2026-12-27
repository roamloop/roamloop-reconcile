# What an ordinary spreadsheet already catches

Two synthetic exports, 25 routine paid controls, eight cancellations. Four questions have different answers.

| Question | Observed result |
|---|---|
| Which cancellations also have a shipped row? | Five. The open-source [orders check, row E](https://github.com/o-podpriatov/shopify-3pl-reconciliation/blob/5266599839c4487cbb4c38469503353afcb0d2ee/reconcile_audit.py#L682-L683) returned exactly those five. |
| Which of those have a clearly later timestamp? | Three. The other two include one earlier shipment and one calendar date without a time. |
| Would an ordinary grouped maximum with known offsets find the same three? | Yes. The check in `compare.py` uses normalized times with second precision on this fixture. |
| Does the all-status report change anything? | Two unmatched records can now be distinguished. One has two cancelled parcels, the other is still processing. A separate missing record stays unmatched. |

**Use the spreadsheet if that already answers your question.** The practical test is whether preserving uncertain cases, parcel-level evidence and decisions across releases helps the person who signs off on the workflow.

## Repeat

From the source root with Python 3.11+ and Node 22+.

```sh
python3 -IB scan/study/compare.py
```

The default command generates local CSVs, checks the joins and the timing control, and returns `null` for the optional reference. [Saved observations](results.json) include the independent program. To rerun that part, review and save [this MIT-licensed source file](https://github.com/o-podpriatov/shopify-3pl-reconciliation/blob/5266599839c4487cbb4c38469503353afcb0d2ee/reconcile_audit.py) **outside** this repository. Verify SHA-256 `c16294e996d539574e517d088efa4ee41fdb5347840d9332a55f384bd49e6914` and use an isolated Python environment with pandas (tested on 3.1.2).

```sh
python3 -IB scan/study/compare.py --reference ../reconcile_audit.py
```

The comparison uses the reference tool's `check_orders` on shipped rows with explicit keys and full matching on the paid controls. The all-status report is used in a separate pass by the local screen. A cancelled order with a shipment is a broader question than a timestamp after cancellation. These results show no difference in merchant outcomes. Both tools can miss a parcel absent from the evidence.

[Try a matched operational review](../PILOT.md)
