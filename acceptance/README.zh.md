# 两箱都停了吗

## 先试一单

双击[离线演练](index.html#zh)。每次先选结论，再看对照。标好想加入验收的案例后，下载 Markdown 清单和只含题组版本与选择的 JSON。页面自带答案。要做独立验收，第一次先跳过演练，直接按下方步骤锁定现行流程的判断。

```sh
python3 -IB acceptance/desk.py --check
python3 -IB acceptance/desk.py --compare handoff.json
```

第一条在本机用合成数据重跑对账器，确认页面可逐字节重建。第二条重跑后比较刚下载的选择。两者都不访问真实订单。

八个合成场景，供实施团队在上线前核对客服能说到哪一步。Python 3.11 以上，在仓库根目录执行。标准库即可，无须联网或商家账号。[English](README.md)

## 先记录现有流程的判断

```sh
python3 -IB acceptance/run.py --prepare ../handoff-round
```

选择尚不存在的目录。首次评审只看生成的三份文件，先别打开源代码、测试或本地结果。按 `READ_FIRST.md` 的分箱清单和两端状态逐题判断。也可用现有流程读取 `cards.json` 中的合成数据。

只填 `choices.json`。将 `method` 设为 `"manual"`（人工）或 `"workflow"`（现有流程）。每题选一个带双引号的值。

| 选择 | 含义 |
|---|---|
| `"evidence_clear"` | 仅指本轮可见证据支持约定范围内已撤清 |
| `"review"` | 暂不承诺，重查或转人工 |
| `"observe"` | 正常观察，没有可宣布的撤单 |
| `"no_result"` | 当前流程无法判断，单列统计 |

先保存第一条命令给出的摘要，再运行第二条查看分歧。两次的 `choices_digest` 应一致。摘要无法证明作答时间或外部系统实际执行。只在本地使用合成记录，不填客户信息、备注、工单或凭据。

```sh
python3 -IB acceptance/run.py --record ../handoff-round
python3 -IB acceptance/run.py --compare ../handoff-round
```

## 只做本机预演

下列命令依次显示本机服务结果、与内置汇总规则的对照、运行单测。均会揭示答案。

```sh
python3 -IB acceptance/run.py
python3 -IB acceptance/run.py --rehearse
python3 -IB acceptance/test.py
```

`self_reported` 仅代表填报。对照只统计一致、不同、未判断。重点检查逐箱逐行差异以及仓先撤时可能增加的复核。原生 Shopify 履约请求和独立货件操作分开模拟。仓库 Completed 可能仍在等揽收。任何结论都不能直接用于放行、退款或承诺货件已停。若独立清单和回读同时漏掉同一行，本工具也看不到。

## 比较两次验收

```sh
python3 -IB acceptance/release.py --demo
```

两版模拟规则都和同一个对账器一致七项。旧版核对两箱状态，忽略时间先后。新版加了时间校验，却只判断第一箱的状态。它修正了仓先撤的分歧，却在另一箱已显示 Completed 时确认整单已撤。演示会按设计退出 1。

按同一方法完成两次交接题，保留两份原始答卷。以下命令也接受两次浏览器导出的 handoff.json。不要混用两种来源。

```sh
python3 -IB acceptance/release.py --before ../previous --after ../candidate --export ../labels
```

对照器按校验过的内容对齐，题号重排不影响结果。固定同一版程序作参考，题卡或绑定内容变化时重新建立基准。0 为一致或旧时间例外已明确保留，1 为仍有分歧，2 为输入或导出位置有误，3 为只有缺测。无论退出码如何，工具都不写订单、不下停发指令。

只有先前已经核准的“仓先撤、店后更新”，才可附加 `--accept-warehouse-first KEY`，值为上一版对应的 `prior_warehouse_first_key`。它只保留同题、同判断、同流程的这一项例外，仍列在 `variances`。它不能核实审批人身份。新分歧、缺测和任何其他例外都不会被豁免。独立 Skill 可比较导出的三份 JSON，按原始规则报告变化，不继承业务例外。
