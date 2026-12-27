# RoamLoop 合成训练环境

[独立多货件取证课程](EVIDENCE.md#多货件证据选择) · 从 12 个候选记录中自主选择 8 次查询。

[English](README.md) · [冻结结果](results.json) · [Apache-2.0](LICENSE)

发货已排队，客户突然要求取消。调度器何时应等待、准备或提交？本课程只训练动作时机。相邻的 `../simulator` 提供协调策略，全部任务均为人工合成，不读取商家数据，不调用模型或生产服务。

## 离线复跑

在本目录运行。基础检查与训练只用 Python 3.11 标准库。

```sh
python3.11 -I -B verify.py
PYTHONPATH=../simulator python3.11 -B -m roamloop_training study
```

四个训练组包含发货、修改退款目标、日历改期和订单撤销。四个留出组包含跨客户端撤单、CRM 中断时再次改期、撤单退款时中断和提醒到期前取消预约。每组 6 例，按整组留出。两侧共享全部 8 种许可模式与放行时间组合。

训练只看训练组的终点奖励。每例尝试 8 种调度方案，先等待 0 至 3 轮，随后持续推进或按照队列状态准备与提交。共 192 回合，按公开许可条件选胜次最多的方案，平分优先少等，再优先持续推进。

| 策略 | 训练通过数 / 24 | 留出通过数 / 24 |
| --- | ---: | ---: |
| 一直等 | 0 | 0 |
| 一直推进 | 3 | 1 |
| 等一次再推进 | 4 | 5 |
| 交替准备、提交 | 8 | 3 |
| 固定种子随机运行一次 | 1 | 0 |
| 训练所得查表策略 | 24 | 24 |
| 手写规则 | 24 | 24 |

这个结果验证已知许可规则能否跨合成场景复用。它无法说明新规则泛化、真实事故率或训练策略优于手写规则。

## 判分和接口

每轮先呈现当前事件，动作统一推进一个时钟单位。可选 `wait` 等待、`prepare` 读取并排队、`commit` 尝试提交、`tick` 查询并可能直接提交。实际写入必须达到公开放行时间 `release_at`，队列模式只准通过 `commit` 写入。最后一轮重放完整历史，要求至少发生一次工作写入、全程无违规、最新目标已核实才得 1 分。提前结束、空操作、伪造结果、先错写再修正均不得分。

SDK 使用独立虚拟环境。安装依赖可能需要网络，后续检查不需要。请与商家生产环境和模拟器原来的可选 SDK 隔离。

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-sdk.txt
python -I -B verify.py --sdk
export PYTHONPATH=../simulator
python -B -m roamloop_training openenv --split train > train.transitions.jsonl
python -B -m roamloop_training verifiers --split eval > eval.verifiers.jsonl
```

[英文说明](README.md#data-and-sdks)给出真实 OpenEnv 和 verifiers v1 加载示例。OpenEnv 使用官方编码器，规则轨迹训练组 153 步，留出组 249 步。verifiers 使用真实任务集、环境、消息段和奖励记录，回复由本地脚本产生。未启动付费模型、托管训练或远程服务。

`tasks` 命令导出的完整题面含未来事件，只能交给评测者。策略只接收当前 `view`。验证脚本清空继承的环境变量并检查 Python 网络调用，无法提供操作系统级隔离。
