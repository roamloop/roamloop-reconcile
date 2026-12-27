# 漫游回路 · 撤单后，第二箱还会发吗？

店里撤了四件货。第一箱已经取消，第二箱还装着另一行商品。客服现在能不能说“都停了”？

[试做八道撤单题](https://roamloop.github.io/release-test/index.html#zh)，也可以双击[离线文件](acceptance/index.html)。这组题是六件商品，和命令行示例的四件商品分开。首次独立验收请直接用下方交接题，避免预先看到结果。

打开[本地对照表](scan/index.html)，先看六笔虚构撤单。再用获准的两份导出，逐笔核对商店撤单时间与仓库发运日期。记录表只留在本机。核对前先看[选列和匹配键](scan/README.md#中文)。

[两版都是 7/8，哪一单退步了？](https://roamloop.github.io/release-test/index.html?view=versions#zh) 在源码根目录运行 `python3 -IB acceptance/release.py --demo`，查看 `new_clear_conflicts`。命令会检出模拟故障，按设计退出 1。

要验收一次连接器升级，先用现有流程判断[八道交接题](acceptance/README.zh.md)。把结论封存后再揭晓差异，尤其关注商品总数没变但每箱货变了的订单。

在解压后的根目录执行。需要 Python 3.11 或更新版本，样例只连本机。

```sh
(cd service && python3 -B -m roamloop_http demo --case split)
(cd service && python3 -B -m roamloop_http demo --case clear)
(cd service && python3 -B -m roamloop_http demo --case swap)
```

第一条看 `completed_seen`。仓库把货件 12 标成了 `Completed`，还需要核实。第二条两个箱子都已撤清。第三条总数没变，点开 `shipments` 就能看到具体哪件货对不上。

[English](README.md) · [HTTP 与 MCP 契约](service/docs/CONTRACT.md) · [部署试运行](service/docs/OPERATIONS.md) · [许可证](LICENSE)

## 一份仓库，三套运行环境

- [商店与仓库回查](service/README.md)收签名事件，两轮回读后给出依据。Agent 通过 `order_status` 查看进度，通过 `check_cancel_clear` 核对当前代，再用 `list_reviews` 找待核订单。只读。
- [跨系统模拟器](simulator/README.zh.md)让三种工人接手同一条指令。试跑 `(cd simulator && python3 -B -m roamloop_reconcile demo last-inch)`。旧指令可能在最后一次读取之后出库，系统要到下一拍才能发现。真正的临门停发需要仓库在出库时拦截。
- [训练环境](training/README.zh.md)提供 OpenEnv 和 verifiers 适配。先用 48 个合成任务练习交接时机，再做[另 48 个三货件取证任务](training/EVIDENCE.md)。后者开局相同的两案，最终判定可能不同。十二张单据只许读八张。

## 现有流程够不够用

在[八笔合成撤单](scan/study/README.md)里，简单的表格公式也找到了相同的三笔较晚记录。按[同批对照](scan/PILOT.md#中文)先记录已有判断，再比有效新增、额外核查和两边都漏的。可从[只读 Skill](skills/parcel-review/SKILL.md)接入。

## 本地验收

```sh
python3 -B verify.py --hashes
```

不安装可选依赖时会跳过 SDK 测试。要跑全套，把[模拟器依赖](simulator/requirements-sdk.txt)和 [ASGI 依赖](service/requirements-ingress.txt)装在同一套 Python 3.11 环境，另建环境安装[训练依赖](training/requirements-sdk.txt)。在根目录运行以下命令，替换两处解释器路径。

```sh
python3 -B verify.py --hashes --sdk-python .runtime/bin/python --training-python .training/bin/python
```

示例数据为合成记录，HTTP 测试使用本机上游。回查范围为一家店、一个渠道、明确分配的整单撤销。服务不会对真实订单、仓库、付款或通知执行写操作。
