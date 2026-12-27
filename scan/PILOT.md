# Did this check change a decision?

[中文](#中文) · [Field mapping](README.md) · [Synthetic comparison](study/README.md)

Work on an approved private machine, outside Git and shared drives. Use Node.js 22+. No account, model, installation or merchant API. To inspect the format, run `node scan/pilot.mjs --demo`. All its decisions and minutes are invented.

## Compare an existing process

Choose one completed interval containing every cancelled order within scope. Include quiet orders, older orders cancelled in the period and all shipment statuses. Keep separately what cannot be exported. Check the Shopify–warehouse key with a known pair. Include only approved fields. Stop if the independent mapping or export coverage cannot be established.

1. Pick a fresh directory. Do this **before** viewing the results. The two worksheets contain Shopify CSV record numbers, including the header, and a local file fingerprint. They omit order identifiers and our predictions. Keep the entire directory and the fingerprint private.

```sh
node scan/pilot.mjs --prepare ../review --shopify shop.csv --shipbob parcels.csv --single-store --key name
```

2. Run the existing process as usual. It can use its own console or a grouped timestamp check. In `../review/existing.json` replace each null decision with `"flag"`, `"quiet"` or `"unknown"` according to whether the process would investigate possible dispatch after cancellation. Include total comparable working time in `minutes`. Do not reorder records.

```sh
node scan/pilot.mjs --record ../review --shopify shop.csv --shipbob parcels.csv
```

Keep the printed `frozen` value independently. It detects a changed baseline when compared with that saved value. It does not prove who reviewed the files or when.

3. Time the local screen, including preparation, follow-up and exceptions at the same standard. Have an independent reviewer resolve cases using warehouse and carrier evidence without showing them the predictions. In `evidence.json` enter the screen’s total `minutes`. Use `"action"` for a confirmed case requiring a change in handling, `"no_action"` for confirmed benign timing, or `"unresolved"` if no independent conclusion is available. Include every order. For a sample, leave the rest unresolved. Never fill in unreviewed orders as benign. Do not include notes.

```sh
node scan/pilot.mjs --compare ../review --shopify shop.csv --shipbob parcels.csv --frozen SAVED_DIGEST
```

## Read the output

Only `later` is a positive timing signal in this comparison. `uncertain` and `unmatched` count separately and still need review. The comparison is deliberately narrower than a whole logistics workflow. `additional_confirmed` is the number of adjudicated actions unique to this signal. Compare with `existing_exclusive_actions`, `missed_by_both` and `additional_cleared`. `full_pairing` only means every label was supplied and resolved. The summary contains counts and timings, no IDs. Counts can be sensitive.

If the existing monitor finds the same changes faster, keep it. If a difference affects a release decision, [recreate it with synthetic orders](../CONTRIBUTING.md) and test again on the next version. A timestamp never establishes loss, savings, physical custody or permission to contact anyone.

## 中文

先冻结现有流程，再看新工具。用同一批获准数据，包括正常单、未命中和较早创建的撤单。按上文依次执行三条命令。工作目录放在本机、代码仓库和云同步盘之外。

1. 第一份表 `existing.json` 只填现有流程会查 `flag`、不会查 `quiet` 或未知 `unknown`。CSV 表头是第一条记录。填入原流程总分钟数，运行 `--record` 后单独保存摘要值。
2. 新流程同样计入导出、核对和跟进时间。另一位复核人按独立仓库和承运记录判断 `action` 确实要改变处理、`no_action` 确认无需改变、`unresolved` 无法确定。未复核的都填最后一项。用 `evidence.json` 记录新流程总分钟数和结论。不要填写任何备注。
3. `--compare` 的 `SAVED_DIGEST` 换成独立保存的值。只把明确更晚的时间当作新流程阳性。重点同时看新增有效、原流程独有、两边都漏、新增后排除和未决。结果只在获准范围内使用。没有改善，就继续用原流程。
