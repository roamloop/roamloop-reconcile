# RoamLoop Reconcile · 撤单之后，包裹还会发出去吗

一张出库单已经排好队。客服接到撤单请求，另一个进程接手。跑下面三条命令，看看包裹在哪一步还能拦下来。

[结果与反例](docs/RESULTS.md) · [自己写一道题](docs/BLIND.md) · [接口边界](docs/BOUNDARIES.md) · [MCP / OpenEnv](docs/clients.md) · [English](README.md)

## 一分钟看完

在解压后的源码目录运行，需要 Python 3.11 或以上。基础演练不用安装库、填密钥或接店铺。

```sh
python3 -m roamloop_reconcile demo order
python3 -m roamloop_reconcile demo merchant-race
python3 -m roamloop_reconcile demo last-inch
```

| 变化发生在哪里 | 观察到什么 |
|---|---|
| 用户先要求发货，队列提交前又要求取消、累计退 2,500 美分 | 最简单的原生工作流仍发货。增加本地意图版本检查就能挡住 |
| 商家后台单独撤单，用户指令版本没变 | 提交前再读一次商家状态，旧指令被撤下，转人工核实 |
| 商家撤单发生在最后一次回读之后，仓库还不知道 | 三种策略都会发货。仓库在受理时也得拥有撤销信息 |

要看仓库先锁住放行的对照，复制下面一行。这个条件需要仓库配合。

```sh
python3 -m experiments.study --emit-case warehouse_first.after_final_read | python3 -m roamloop_reconcile demo -
```

## 换一张日历或一笔退款

```sh
python3 -m roamloop_reconcile demo calendar
python3 -m roamloop_reconcile demo new-uid
python3 -m roamloop_reconcile demo wallet-split
python3 -m roamloop_reconcile demo confirmation-delay
```

`calendar` 检查改口后有没有发出旧消息。`new-uid` 里预约 A 改期后成了 A-2，旧响应迟到，同一客户还有一个不能动的 B。`wallet-split` 里先有一笔 1,200 的退款在途，用户要求累计退到 2,000。原交易结算后只补 800。`confirmation-delay` 说明多做一次读取也可能错过承诺时点。

`bench` 有三个主要列。`native` 使用稳定请求号、同参重试、去重、单资源版本条件、读回和按时轮询。`native_fenced` 再加本地意图版本和旧队列作废。`reconcile` 还要核实跨系统的前提和已提交的旧任务。列内的数字是模拟服务读取次数。

同一批脚本可反复跑。`replay order` 输出单策略完整轨迹，`compare order` 并排输出三个策略，`wire order` 展示模拟接口字段。看到 `verified` 时请留意 `verified_step`。外部状态还会变化。独立判分器按每次不可撤回的动作和预定窗口检查。

## 从一个进程移交给另一个

[跨进程命令](README.md#operate-it-across-restarts)只需一个新 SQLite 文件。首个进程显式 `reset`，后来接手的客户端先读 `state`。`next` 提供下一步建议，`pending` 是待交付指令，`inflight` 记录可能已经提交、还要回查的异步作业。若需人工核准，操作者先读对应的 `edit` 再 `resolve`。给重复请求同一 `request_id`，给并发修改加 `expected_revision` 和 `episode_id`。数据库只用于本地沙盒。

[接线说明](docs/BLIND.md)列出了事件、时间、字段及匿名配对导出方法。评测者可以在[受限 OpenEnv 环境](docs/worker.md)里固定故障到达时点，让待测程序只决定何时行动。所有出库、退款、通知和钱包变化都发生在模拟器里。

## 从头复验

```sh
python3 -m unittest discover -s tests -v
python3 -m experiments.study --check
```

未安装可选 SDK 时会跳过相应测试。第二行复算 264 份策略轨迹，核对[结果表](docs/outcomes.csv)及完整轨迹摘要。样例有意挑选了分歧点。它们不能用于推断真实商家故障率或收费能力。

要看程序在仓库受理后、回执写入前退出会怎样，运行 `python3 -m experiments.split_commit --pending`。程序和模拟仓库各用一份临时数据库。`--check` 重放[112 次子进程退出](docs/split.csv)，核对发货、退款、同步及通知请求。

[Apache-2.0](LICENSE) · [声明](NOTICE)
