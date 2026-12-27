# 拆单撤销回查 · HTTP 与 MCP 契约 v2

适用范围为一家商店、一个 ShipBob 渠道、整单撤销，每个库存单位对应一个订购单位。只读，验收用本地 HTTP 上游。独立客户端 [exercise.py](../examples/exercise.py) 只用标准库，启动两个真正的进程，验证签名收件和重启回查。

## 一次黑盒复测

进入解压后的 `service/`，用 Python 3.11 或更新版本执行。第一行是自带正对照。第二行供独立测试者启动被测服务，替换 9901 为自己本机 Mock 的端口。每个独立场景用新数据库。同一场景中的重投、重启与乱序事件继续使用原库。

```sh
python3 -B examples/exercise.py
python3 -B -m roamloop_http serve --port 0 --mock-port 9901 --db case01.sqlite --bindings examples/bindings.json
```

服务首行打印 `{"address":"127.0.0.1","mode":"fixture","port":…}`。端口取实际整数。上下游都只连本机，两个上游用同一 Mock 端口，按方法和路径区分。开启 `--mock-port` 时使用公开测试串，忽略所有环境凭据。不要接入公网。真实接收模式不暴露 `/_test` 路由。

| 对服务的请求 | 响应 |
|---|---|
| `GET /healthz` | 200，固定 `{"ok":true}`。只检测进程是否响应，无商店、路径、队列或密钥信息 |
| `POST /hooks/shopify` | 200，`receipt` 取 `queued`、`duplicate` 或 `unmapped`。原始正文变更但投递号复用返回 409。此时上游应收到 0 次请求 |
| `POST /_test/run` 空正文 | 同步处理一个到期任务，返回 `phase`、`order`、`generation`、`attempt`。无任务仅返回 `{"phase":"idle"}` |
| `GET /_test/orders/501` | 200，返回本代 `phase`、`result` 等。未投递为 `absent`。键入未绑定订单返回 404 |

签名针对[完整原始字节](../examples/hook.json)，包括末尾换行。JSON 需要 `id`、带时区的 `updated_at`。提供 `admin_graphql_api_id` 时须匹配。`orders/cancelled` 还要提供不晚于更新的 `cancelled_at`。`orders/updated` 可以传空取消时间。限定单一 `Content-Length`、JSON、无压缩、最多 1 MiB。

```python
import base64, hmac
from pathlib import Path
raw = Path("examples/hook.json").read_bytes()
mac = hmac.digest(b"not-a-production-key-for-http-tests", raw, "sha256")
headers = {
    "Content-Type": "application/json",
    "X-Shopify-Shop-Domain": "fixture-green.myshopify.com",
    "X-Shopify-Topic": "orders/cancelled",
    "X-Shopify-Hmac-Sha256": base64.b64encode(mac).decode("ascii"),
    "X-Shopify-Webhook-Id": "unique-delivery-01",
    "X-Shopify-API-Version": "2026-07",
}
```

验签失败为 401，域不符为 403，形状、时间戳或重复头异常为 400，存储忙为 503。按投递 ID 去重。多个不同投递可以共享 `X-Shopify-Event-Id`。头部不在正文签名覆盖范围内，固定单店，独立密钥，绝不从入站数据选择远端地址。[Shopify 原始正文验签](https://shopify.dev/docs/apps/build/webhooks/verify-deliveries) 和 [Webhook 头](https://shopify.dev/docs/apps/build/webhooks/delivery-structure)。

## Mock 回复约定

按商店、仓库、商店、仓库交错读取。正常一页共四次，遇到协议错误可提前结束。每次均返回 `application/json`。直接使用 [store.json](../examples/store.json) 与 [warehouse.json](../examples/warehouse.json) 可以复现正对照。自定义订单要在首次建库前提供独立的[映射](../examples/bindings.json)。

| 上游 | 请求 |
|---|---|
| 商店 | `POST /admin/api/2026-07/graphql.json`，`Host: fixture-green.myshopify.com`，`X-Shopify-Access-Token: fixture-shop`。正文为 [query](../examples/order.graphql) 和 `variables = {"id":"gid://shopify/Order/501","after":null,"lineAfter":null}` |
| 仓库 | `GET /2026-07/order/9001`，`Host: api.shipbob.com`，`shipbob_channel_id: 71`，`Authorization: Bearer fixture-wms` |

商店按 `data.order.fulfillmentOrders.nodes` 返回。每张履约单需有 `id/status/updatedAt/order.id/fulfillmentHolds[].id` 与 `lineItems.nodes`。没有锁显式返回空数组。行含 `id/lineItem.id/totalQuantity/remainingQuantity`。连接均有 `pageInfo.hasNextPage`，还有页须给 `endCursor`。外层续页替换 `after`。内层按 [续行查询](../examples/lines.graphql) 返回 `data.fulfillmentOrder` 与同一单头，最多 32 个请求每次商店读。响应含 `errors` 时不采信部分数据。[可见范围](https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentOrder)、[库存行](https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentOrderLineItem)、[多锁标识](https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentHold)。

仓库按 [Get Order](https://developer.shipbob.com/2026-07/api/orders/get-order) 返回顶层 `id/channel.id/status/shipments`。货件含 `id/order_id/status/last_update_at/products[].id` 和每个产品的 `inventory_items[].id/quantity`。如果另给顶层 `products`，按产品 ID 比总件数。仓库状态按 [ShipBob 定义](https://developer.shipbob.com/2026-07/status-reference)，`Completed` 也可能等待揽收，不能据此推断已送达。不可见字段、身份冲突、无法表示的套件或重复库存行均需复核。

[映射](../examples/bindings.json)把订单行 51 的三个单位从履约行 311 分配到货件 11 和 12，产品 401、库存 411 各占 1 和 2。行 52 另有一个单位随货件 12 发出。比较时以 ID 和数量为准，顺序、SKU 文本和收货信息不参与。ID 为正整数。清单、渠道、店铺、测试模式绑定数据库，变动时拒绝打开旧库。

## 打分

唯一可认定本轮观测一致的组合是 `phase == "done"` 且 `result.cancel_clear == true` 且 `result.outcome == "observed_cancelled"`。它仅描述约定范围在两次采样中的状态。其他情况均不可对外声称已撤清。`done` 单独使用仅代表本次回查结束。

- 商店有取消时间，所有绑定履约单均为 `CANCELLED`，无剩余单位和锁。订单与所有货件均为 `Cancelled`。货件集合、逐行归属、库存和数量完全相符，前后两次读数一致。
- `result.changes` 列出缺失或新增的 ID。`result.shipments[].items` 展示期望与实读。`store_holds`、`completed_seen` 保留具体 ID。`reasons` 会并列给出多项原因。
- 无撤单意图时最多 `observed_only`。差异或缺证据时 `review`。`completion_seen`、`previous_scope_change` 等证据不会因下一次少返回一行而消失。需要新基准时由人独立核对并保留旧库。
- 同店水位取已收 `updated_at` 最大值。每个对象记录已见时间和摘要。相同时间不同事实或时钟倒退先复查。同一时间出现冲突时，需要较新的观测才能消解。时间戳按 UTC 比较，接受有时区的整秒或 1 至 9 位小数。撤单时，货件时间早于事件水位或取消时间则记 `warehouse_before_trigger`。这是保守的待核条件，跨系统时钟不能证明因果，可能把已先撤销的旧货件也留给人核对。
- 暂时性读失败、翻页漂移、前后读数变化和单纯时间滞后先 `retry`，`retry_at` 是 Unix 秒。再次 POST 取到期任务。默认 2、4 秒后最多再试两次，服务端限速提示可延长等待。新事件抢先到达时旧代任务返回 `superseded`，过期工人返回 `lease_lost`，新代必须重读。还有旧任务在途时 `result` 可以为空。
- 这套契约不覆盖部分退货、换货、套餐换算、扣费或退款证明。没有真实外部写操作和仓库侧原子停发能力。

## 交接时哪些事实不能忘

- 同一家店的多笔订单必须属于同一渠道，各自有独立的仓库订单、货件、履约单、履约行、商店订单行。一个订单行可以分在本单的多个箱子内。按类型检查 ID 归属。
- 游标不能重复，明确声明有下一页后不能交空页。完整读完之前，缺行不代表少货。每页里能确认归属的新增行、数量或身份变化会立即记入本地库。另一页失败后仍保留这些证据。
- 每个工人在下一次外部请求前保存单侧证据。即使同一回复中另一个箱子缺字段，已确认归属且完成的箱号仍保留。仓库整单回过已履约或部分履约时，`warehouse_fulfillment_seen` 单独记下，不据此推断哪一箱被送达。
- [ShipBob 2026-07 单笔订单](https://developer.shipbob.com/2026-07/api/orders/get-order) 的 `Fulfilled`、`PartiallyFulfilled` 和兼容写法 `Completed`、`Partially Fulfilled` 都触发整单记录。先核对订单和渠道，再保存此事实，即使 `shipments` 缺失或为 `null`。货件级别只把 `Completed` 计作已完成，`OnHold` 与 `On Hold` 都需要复核。其他未支持的枚举仍暂停判断。
- 单次租约为 180 秒。取到 SQLite 写锁后再核对时间和票据。中断后重领，`interrupted_read` 表示无法还原上个进程在最后一次落盘前看到的全部内容，须人工复核。重领保留上一工人已存入的证据，过期票据无权提交结论。正常 429 退避不会产生此标记。
- `started_at` 和 `checked_at` 是本机开始读、提交结果的 Unix 秒。默认从开始读起 300 秒后显示 `expired_observation`，系统时钟早于提交也不判清。新一代排队即使尚未执行也立刻撤掉上一代的结论。500 毫秒内的两次读取也不排除之后再变。
- 旧版库的证据格式与本版不同，打开时会拒绝。保留原件，新建库前由操作人独立核对过往争议。不要通过换库绕过待核事项。

## 同一份证据交给 Agent

测试时先运行上面的接收进程，随后在同一个 `service/` 工作目录运行下列命令。使用安装了 `mcp==2.4.1` 的 Python。MCP 客户端应把进程的标准输入、输出接管为协议传输，不应把命令打印结果当成 JSON 文件。运行 `python3 -B -m unittest tests.test_views` 能自动拉起两位客户端。另有一个独立的 [Node 示例](../examples/agent.mjs)。

```sh
python3 -B -m roamloop_http mcp --bindings examples/bindings.json --db case01.sqlite --fixture
```

收件和回查可以重启，MCP 可以保持连接。每次调用都另开只读事务。`--fixture` 必须与接收进程一致，使用实际收件库时去掉它。不给 MCP 进程传商家凭据。没有任意 SQL、指定主机、改配置或写订单的工具。

| 工具 | 参数示例 | 返回 |
|---|---|---|
| `check_cancel_clear` | `{"order_id":"501","expected_generation":1}` | `cancel_clear`、`generation`、`phase`、`outcome`、`reasons`、时间和模式。省略 `expected_generation` 时查询当前代。要求的代数不符时固定返回 false |
| `order_status` | `{"order_id":501}` | 同上，另有商店时间、最近一次尝试序号、货件摘要和已见完成清单。两张清单各限 25 行，超过时 `truncated=true` |
| `list_reviews` | `{"limit":25}` | `reviews` 含排队、执行、重试、过期和待复核订单。`limit` 是扫描订单数，范围 1 到 100。只要 `next_after_order_id` 非空就传作下页 `after_order_id`，即使当前 `reviews` 为空 |

从 0.2.0 起，`order_status` 的 `completed_scope="order_history"` 表示 `completed_seen` 合并该订单已持久化的历史风险与本次结果。检查中、等待重试或新代排队都能查到。`completed_count` 是完整历史数量，`shipment_count` 只数本代结果。两者可以分别是 1 和 0。无判定时 `outcome` 与 `checked_at` 都为空。未提交的读数可能随进程退出而丢失，接手工人会记录 `interrupted_read`。本机夹具的 HTTP 订单记录在有任务时另给 `historical_completed` 数字数组。

订单号输入为正整数或十进制字符串，输出 ID 用字符串避免客户端丢精度。阶段为 `absent/waiting/checking/retry` 时不可能判清。未绑定订单、非法参数和存储不可用通过 `isError=true` 返回错误，错误内容有 `cancel_clear=false`。成功时 `structuredContent` 与文本 JSON 相同。Agent 若要继续用先前看到的结果，应在下一步带上代数再查一次。

## 黑盒演练

1. 用新库启动接收进程。第一次给订单 501 投递签名事件，MCP 应显示 `waiting`。在调用 `/_test/run` 之前，上游请求数为零。
2. 让 Mock 依约定回复两轮，比较 HTTP 和 MCP 的代数及状态。重新投递不同 ID 的事件，原结论应立即失效。
3. 在任一请求中断开上游。临时失败应进入 `retry`，到期后再运行一次。进程若被杀而未释放租约，等待原租约到期再重领。不要改写数据库或回拨时钟模拟真实过期。
4. 实际接收模式仅有 `GET /healthz` 和 `POST /hooks/shopify`，没有测试执行和查询路由。可用任意独立的本机合成签名串配合普通 `serve` 验证，勿提供商家令牌或运行 `work --live-read`。
