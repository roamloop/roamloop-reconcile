# RoamLoop Reconcile HTTP

A store cancelled four units. The warehouse split them across two shipments. One shipment is already marked `Completed`. Can support tell the customer everything stopped?

```sh
python3 -B -m roamloop_http demo --case split
python3 -B -m roamloop_http demo --case clear
python3 -B -Werror -m unittest discover -q
```

Python 3.11+ and the standard library are sufficient. Run from the `service/` directory. Both demos send signed bytes to a local HTTP listener, replay a delivery, restart the receiver and query two local provider fixtures. No access tokens or live store are used.

In `split`, shipment 12 appears in `completed_seen`. In `clear` both shipments match the approved allocation and both show `Cancelled`. Only the second result sets `cancel_clear`. Try `swap` for an equal total with the wrong units in one box.

[HTTP contract and reproducible fixtures](docs/CONTRACT.md) · [Independent black-box example](examples/exercise.py) · [MCP and deployment](docs/OPERATIONS.md) · [License](LICENSE)

## Scope

Read-only candidate, 0.2.0. One shop, one channel, explicit allocations for all fulfillment lines in a full cancellation. It reports what the two systems showed. A webhook receipt only means the work was recorded. No release, cancellation, refund or customer notification is sent. Completed shipment evidence needs follow-up with the warehouse.

A trusted, independently maintained [unit map](examples/bindings.json) is required. It is deliberately separate from the current API responses. A restricted Shopify token can hide fulfillment orders even after the last page. A missing line blocks clearance. The service cannot identify a line missing from both the map and every upstream response.

## Separate local processes

Use a private directory and a store-specific webhook secret. Keep the listener behind an HTTPS terminator that forwards unmodified bytes and validates incoming requests. Use a dedicated signing context per store. Set environment variables in the receiving and worker processes separately.

```sh
python3 -B -m roamloop_http serve --bindings bindings.json --db inbox.sqlite --port 8765
python3 -B -m roamloop_http work --bindings bindings.json --db inbox.sqlite --shop "$SHOP" --channel "$CHANNEL" --live-read
python3 -B -m roamloop_http show --bindings bindings.json --db inbox.sqlite --order 501
python3 -B -m roamloop_http recheck --bindings bindings.json --db inbox.sqlite --order 501
```

Only the receiver needs `SHOPIFY_WEBHOOK_SECRET`. The explicit `work` command processes one due job by default. With `--loop` it polls for due work. It needs `SHOPIFY_ACCESS_TOKEN` and `SHIPBOB_TOKEN` and would make real HTTPS reads. The shop and numeric channel must match the approved map. `recheck` adds a local job without clearing history. There is no automatic scheduler. Test databases cannot be reopened as live databases.

The default listener is for development. Use the [ASGI receiver](docs/OPERATIONS.md) behind a supervised private ingress for a deployment trial. Before live use, confirm access scopes and API versions with the merchant, validate the allocation export against their data, set retention for the private database and log, and provide a monitored HTTPS ingress and job runner. The adapters were tested against local HTTP doubles, without connecting to a merchant.

## 中文

一行商品分在两箱里，第二箱还混装了别的货。商店撤了单，仓库却只撤了第一箱。运行上面的 `split`，看 `completed_seen` 里的货件号。再跑 `swap`，两箱总数没变，同箱两种货各差一件。看 `shipments[].items` 就能定位差异。

只用本机样例时，先运行 `python3 -B examples/exercise.py`。逐字段说明和外部测试步骤见[本机 HTTP 契约](docs/CONTRACT.md)。这个版本只回读状态，未连接真实商家。
