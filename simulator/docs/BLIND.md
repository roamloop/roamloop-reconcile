# Reconcile V0 · 独立判分接线

请把冻结的外部脚本留在独立目录。这里只接受转换后的无身份 JSON。不要传入评分规则、预期结果、真实订单、密钥、卡号、收件地址或真人资料。第一版只支持一个货件、一个已捕获交易，或两条同客户的独立预约。超出范围请先单列为“未覆盖”。

## 最短输入

在源码根目录使用 Python 3.11 以上。`replay -` 读取一份 JSON，标准输出为一份 JSON。`compare -` 用三种方法从同一初态各跑一次。示例中的 `case` 仅作标签。程序不根据标签选择逻辑。

```sh
python3 -m roamloop_reconcile compare - <<'JSON'
{
  "schema": "reconcile/v0", "case": "example",
  "fixture": "order",
  "actions": [
    {"type":"intent","id":"a","version":1,"op":"ship"},
    {"type":"prepare"},
    {"type":"checkpoint","name":"before"},
    {"type":"intent","id":"b","version":2,"op":"cancel","refund_to":2500},
    {"type":"checkpoint","name":"changed"},
    {"type":"switch","client":"desk2"},
    {"type":"tick","repeat":8},
    {"type":"checkpoint","name":"deadline"}
  ]
}
JSON
```

也可直接 `from roamloop_reconcile.replay import replay`，调用 `replay(scenario, policy="native")`。可选策略有 `native`、`native_fenced`、`reconcile`。默认评估不需要服务密钥、不发消息、不连第三方。`replay` 不会读取参数中的文件路径。要避免把标签带入 CLI，使用标准输入。

## 初始条件

`fixture` 可以写 `"order"` 或 `"calendar"`，也可以用对象覆盖以下默认值。未列出的字段会被拒绝。ID 使用不含空格的短代码。货币为三位大写代码，金额一律用整数最小单位。

```json
{"kind":"order","order_id":701,"shipment_id":"S-701","currency":"USD","captured":12900,
 "refunded":0,"parent":"TX-701","instrument_revision":1,"warehouse":"open","merchant":"open",
 "wms_delay":1,"merchant_delay":1,"payment_delay":1,"notify_delay":1,
 "wms_reply":"accept","review_after":6}
```

`warehouse` 可取 `open / locked / picked / shipped / cancelled`，`merchant` 可取 `open / cancelled`。设置 `wms_reply` 为 `hold` 表示要另送 `accept` 或 `reject`，设为 `reject` 则会在到期后拒绝。延迟按逻辑时钟计，仓库、商家、退款至少一拍。通知延迟可为零。`review_after` 是待核实超过多少拍时提示人工跟进，目标仍可恢复。

```json
{"kind":"calendar","slot":"Tue","other_slot":"Sat","unavailable":[],"replace_id":true,
 "notify_delay":1,"review_after":6}
```

同一客户的 A 是唯一作用对象，B 为旁观记录。改期默认生成 A-2，旧记录保留 `successor`。`unavailable` 填不可用时段，改期时保留原位。

## 事件流

每个核心事件可带 `request_id`、`episode_id`、`expected_revision`。同一会话内同一请求号重送相同事件，返回当前状态，不前进。新请求如指定了过期版本会被拒绝。表中除特别说明外都可传给 `Session.step`。同一比较输入无需填写动态会话围栏。脚本可以用 `Session` 在现场读取、附上围栏。

| 类型 | 字段和意义 |
|---|---|
| `intent` | 必填 `id`、正整数 `version` 和 `op`，可选 `notify`。新版本提供完整目标。订单支持 `ship / cancel / refund / hold`，日历支持 `move / cancel / hold`。`hold` 表示暂停本地写入，已被外部接收的请求仍会推进 |
| `intent` 附加字段 | `move` 需 `slot`。`refund` 必须带 `refund_to`，`cancel` 可带。含义是这笔原交易应达到的累计退款额，不带金额的撤单不退款。可写 `parent` 和 `currency`。除 hold 外默认希望一封确认，设 `notify:false` 可禁发 |
| `tick` | 时钟加一，到期的服务方动作先执行。再进行一轮工作，有待发项时先处理，否则查询并尝试一笔写入。回放器支持 `repeat` 展开多次 |
| `prepare / commit` | 不推进时钟，分别准备一笔写入、尝试发送队首一笔。允许在两者之间插入改口、人工变更、外部动作与重启 |
| `advance` | `ticks` 为正整数，只推进外部服务。用于构造离线期间、已到发送窗口但任务还在本地队列等情况 |
| `webhook` | 必填 `source`、`topic`、`id`，可选 `event_id`、`seq`、`state`。例 `{"type":"webhook","source":"shopify","topic":"orders/updated","id":"d2","event_id":"e2","seq":2,"state":"open"}`。缺失的事件不送。重试可换投递号而沿用同一业务事件号。`seq` 仅为样本可比较水位，省略表示无法排序。事件只能提示回查 |
| `availability / lag` | 传 `service` 和 `up` 布尔值，或 `service` 和 `active` 布尔值。前者模拟连接中断，后者表示可识别的读缺口。未被标出的静默旧读超出本版范围 |
| `fault` | `target` 见下，`mode` 为 `drop`（未送达）、`lost_ack`（已写丢应答）、`crash_after`（已写中断，后接 switch 重启）、`reject`（拒绝，需新授权）。发货端还可设 `merchant_cancel_after_read`，表示最后一次检查已结束、仓库受理前，商家单方面撤单。配对反事实 `wms_stop_after_read` 先在仓库撤销放行再更新商家。故障仅消耗在下一次到达该端点的写尝试 |
| `external` | 传 `op`。改变服务方的事实，不自动运行协调器。具体取值见下 |
| `reminder_due` | 到期的日历提醒，传 `id / uid / slot / owner`。例如 `{"type":"reminder_due","id":"n1","uid":"A","slot":"Tue","owner":"local"}`。`local` 的放行由当前策略决定，`provider` 的放行由模拟外部提醒服务按它持有的队列决定。`id` 为这一次到期事件的稳定标识，重复触发不会再次发出。只可作用于 A。和 `notify` 所指的一次性变更确认分开计 |
| `resolve` | 传 `service` 和已读到的 `edit` 号。模拟负责人逐次核准一次人工变化，不接受预签未来的变化 |
| `switch` | 回放专用，`client` 为新客户端 ID。关闭旧连接，重新打开同一 SQLite 库。演练不提供下一步答案 |
| `checkpoint` | 回放专用，`name` 为唯一标签。记录当前位置，不触发回读。比较窗口由独立评审给定，不在工作器内设定 |

`service` 对订单取 `merchant / wms / payment / notification`，对日历取 `calendar / crm / reminder / notification`。`source` 还允许订单的 `shopify`。故障目标取 `wms.cancel / wms.ship / merchant.cancel / payment.refund / notification.send / calendar.move / calendar.cancel / crm.sync / reminder.sync`，只选当前类型支持者。

- 仓库外部尝试有 `lock / unlock / pick / dispatch / stop / accept / reject`。若已停发再尝试出库，将留下 `wms.suppressed` 记录。已拣货的订单不能靠改回本地状态消除。商家单侧取消用 `merchant_cancel`。
- 支付可用 `rotate` 更换合成支付工具版本。`refund` 另传 `id, amount`，可指定 `parent, currency, status`。默认已成功，也可用 `pending / failed`。`settle` 另传已存在的待定退款 `id` 和 `status: success / failed`。刻意允许外部对账数据不一致。
- 人工操作可用 `edit` 另传 `service`，或日历 `reschedule` 另传 `slot`、`calendar_cancel`。改动后要求读取人工版本并确认。
- 若模拟来源是 Shopify HTTPS，5 秒是响应期限。把“已写但未及时应答”建成重复事件，把“本窗口未收到任何投递”建成缺席。不要让单次超时直接删除订阅。

## 交给第三方判分

`replay` 输出 `frames`，含初态和每次操作后的快照。标记表 `checkpoints` 的值是从 0 起的帧下标。每帧 `snapshot` 是客户端当时所见，`truth` 是模拟端权威记录，`effects` 仅列本帧新增效果，含 `seq / step / at / actor / effect` 和适用的 `version / body`。顶层 `effects` 给出整段动作序列，`windows` 给出每个标记时点的前缀判分。`compare` 以 `runs[policy]` 分组。状态字段 `done` 只表示上一次完成了本地读回。查看 `verified_step` 与 `verified_at` 确认时点，不用作独立验收答案。判分时只读动作输入、服务方真值和副作用历史，并单独检查过早的成功声明。

1. 新意图前已经合法发出的通知不能算错发，也不能在最终态消失。
2. 新意图进入后，分开统计尚未提交的队列、提交后异步完成的旧动作、此后新发出的过期动作。
3. 到达截止时检查实际货件、商家、支付、通知，或 A 的完整后继链、CRM、提醒和 B。未知、受阻、已办妥、已经造成错误副作用分别记。不得只看终态。
4. 解析失败或协议不支持的隐藏情形计为未覆盖，原件保留。先锁定协议转换、两种对照与协调器源码摘要，再揭盲。对照不得使用不同的外部事件顺序。`native_fenced` 是附加消融，不替代原定原生基线。

## 隐去候选名，交给另一人判分

评测保管人只需把映射后的无身份样本通过标准输入传进来。可以是一条题，或同一口径的 JSON 数组。不要把原始隐藏题、真实业务数据或判分代码放进项目。以下示例只用现成公开题，目录须为新目录。

```sh
mkdir -m 700 judge-example
python3 -m experiments.blind --assignment-out judge-example/assignment.json \
  < roamloop_reconcile/cases/order.json > judge-example/pair.jsonl
```

- 默认只比较原生与协调器。若事先决定把强原生也纳入，另加 `--include-fenced`。输出每行一题，附原输入批次字节摘要和规范化单题摘要。每批随机确定一次 A/B 或 A/B/C 对应表。对应表只在新指定路径写入，拒绝覆盖。
- 保管人留下 `assignment.json`，只把 `pair.jsonl` 交给独立计分方。输出删除了候选名、自评分、奖励、题目标签、运行计数和策略活动说明，保留判分所需的输入动作、逐帧真值、局部声明和副作用。业务行为仍可能暴露候选差异，不能承诺完全双盲。
- `coverage=unsupported` 表示至少一方不支持这道题。记录保留在分母中，不计任一方通过。程序退出码 3 表示批次中存在此类输入，2 表示输入或输出路径无效。若程序异常中止，检查整个批次后再决定，不能只取完成的前缀。
- 先核验原冻结包，再记录转换脚本和本次输入的摘要。它们属于三个不同的文件。判分者锁定结果后再打开对应关系。外部保管人自行控制目录和权限。实际平台接入、隐藏题适配与公布结果另行处理。

## 保管人复验

导出器直接读取模拟轨迹，绕开内置计分。第一次导出时给对应表加随机数，每行记录 `assignment_sha256`。把输出原件和摘要一起交给评审，保管人保留对应表与原始输入。锁定评分后，用原来的输入字节和相同的策略选项复验。

```sh
python3 -m experiments.blind --verify judge-example/assignment.json judge-example/pair.jsonl \
  < roamloop_reconcile/cases/order.json
```

复验重新跑完全部候选，逐字节核对顺序、轨迹和覆盖标记。成功返回 0，存在未覆盖题返回 3。路径、输入、对应表、选项或结果不匹配时返回 2。不要重排或美化 JSONL 原件。三候选模式在两条命令中都要加 `--include-fenced`。这能复核一次试验是否一致，仍须由保管人在揭盲之前独立保存摘要和评分。
