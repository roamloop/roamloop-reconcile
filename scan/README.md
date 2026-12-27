# Compare cancellation and ship dates

Save [index.html](index.html) to an approved device. Open the saved file offline. It contains the complete checker. Use the examples first. With real data, keep the original files private, including the count summary. [中文](#中文)

## Prepare the exports

1. Use one store and one import path. In [Shopify](https://help.shopify.com/en/manual/fulfillment/managing-orders/exporting-orders), export orders. Keep `Name`, `Id` as text and `Cancelled at` with its offset. Retain both keys when possible to identify ambiguous pairs. The [date filter](https://help.shopify.com/en/manual/fulfillment/managing-orders/viewing-orders/filtering-orders) may select order creation dates. Include older orders cancelled during the interval.
2. Export **all statuses** for the same scope from [ShipBob Orders Report](https://support.shipbob.com/s/article/Orders-Report). Keep `Store Order ID`, `Shipment ID`, `Order Status` and `Ship Date`. Retain `Ingestion Channel Store`, `Ingestion Channel`, `Source`, `Sales Channel` and `ShipBob Master Order ID` if available. `Fulfillment Status` measures SLA. Do not substitute it for `Order Status`.
3. Remove customer and payment fields, addresses, notes, SKUs and contact data. Export UTF-8 comma-separated copies with the original English headers. Do not open IDs as spreadsheet numbers. Each input is limited to 24 MiB and 60,000 data records.
4. Verify which Shopify key the integration actually used with a known pair. No automatic fuzzy matching. Key `name` compares the exact display name, `id` the exact order ID and `digits` strips one initial # from numeric Shopify order names. Both columns can match different orders. Check this independently before drawing conclusions.

[Compare against the current process](PILOT.md) · [When a grouped maximum ties](study/README.md)

## Machine output

Node.js 22+, from the source root. The same engine runs in the browser. The CLI emits counts only.

```sh
node scan/scan.mjs --demo
node scan/scan.mjs --shopify shop.csv --shipbob shipments.csv --single-store --key name
```

Add `--mdy` only after confirming that slash dates in the warehouse report are month/day/year. No parameter guesses a Shopify time zone. Exit 0 means there was a matched cancelled order. Exit 2 means invalid input. Exit 3 means there were no cancellations or none matched. No exit code grants permission to issue a refund, cancel a parcel or notify a customer.

## What counts

Each unique cancellation appears once. CSV record numbers include the header. Product rows sharing a shipment ID are grouped. UTC offsets are parsed explicitly. A whole date denotes its entire UTC day for ShipBob. Overlapping time intervals cannot establish which event came first.

- `later` means at least one coherent dated shipment row (Shipped, Completed, Fulfilled or Delivered) has a time interval strictly after the cancellation interval. Other parcels can lack evidence. See `later_with_gaps`. Check the warehouse and the carrier. [Completed can include waiting for pickup](https://developer.shipbob.com/2026-07/status-reference).
- `uncertain` includes ambiguous matching, multiple parent orders, conflicting timestamps or fields, unfinished status, missing times and overlapping intervals with no confirmed later date. `before` includes an earlier dated shipment and no unresolved parcels. `cancelled` describes only visible cancelled rows. `unmatched` means no warehouse key matched.
- Rows without a warehouse store key are counted separately. A [copied shipment](https://support.shipbob.com/s/article/Copy-or-Cancel-Orders) may have no store key. A missing shipment on both sides cannot be detected by this comparison. The [service](../service/README.md) needs an independent unit map.
- `first_shipment_later` uses export order. Reordering the same rows can change this baseline. A grouped maximum can produce the same flags on clean tables. Use the existing warehouse console or OMS as a stronger comparison.

Before viewing the results, freeze the set of orders the existing process flagged. Record comparable elapsed time including export and review. Manually verify each discrepancy and a sample of quiet cases. Mark **additional** only when it changes a real action, is independently confirmed and had not already been caught. Use **undecided** when that check is missing. The summary is self-reported. File imports reset labels. No identifiers or notes go into the summary. Counts may still be sensitive.

## 中文

在获准使用的设备上保存并双击 `index.html`，无需联网。先试合成样例。两份 CSV 限同一店铺、同一入仓渠道，按上文保留英文原列名，事先删去所有客户资料。先用一笔已知订单核准 `Store Order ID` 对应的是 `Name`、`Id` 还是去掉 # 的数字。日期筛选可能按下单日，别漏掉更早下单、近期才撤销的订单。仓库要导出所有状态，人工补发可能没有关联键。

只看第一箱受行序影响。请事先冻结仓库控制台或原流程已发现的集合，算上等待导出与人工复核的时间。只把独立核实且会改变处理动作的漏项标成新增。时间先后无法证明损失。浏览器里切换文件会清空标记，汇总没有订单标识，但仍应留在商家侧。

## Rebuild

Run `python3 -IB scan/build.py` from the repository root after editing the source files. Verify with `python3 -IB scan/build.py --check` and `node --test scan/*.test.mjs`.
