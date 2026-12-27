# 哪一方说了才算

这里模拟一件已付款、交给一家仓库履约的包裹。客户可以改主意，仓库不能把已出库的包裹变回未出库。所有 ID、金额和消息都是构造样本。

## 能力分开

| 问题 | 参考接口 | 本地怎么核对 |
|---|---|---|
| 买方助手能查哪一单 | [Shopify Order MCP](https://shopify.dev/docs/agents/orders/order-mcp) 的 UCP 2026-08-25 能力只有 `get_order`，限该渠道发起的订单 | 独立 stdio 实例只列这个工具。测试时只接受样本的订单和占位来源，不解析远程 profile |
| 消息重复或迟到怎么办 | [订单 webhook](https://shopify.dev/docs/agents/orders/order-webhooks) 传送订单快照，区分投递 ID 和商家事件 ID。[HTTPS 投递说明](https://shopify.dev/docs/apps/build/webhooks/verify-deliveries)规定了 5 秒响应窗口，未收到响应或错误时会在随后 4 小时内重试 8 次 | 同一业务事件不同投递只触发一次提示。水位可比较时忽略更旧提示。无论通知是否到达，都可重新读权威记录 |
| 对方接到撤单请求了吗 | [fulfillmentOrderSubmitCancellationRequest](https://shopify.dev/docs/api/admin-graphql/latest/mutations/fulfillmentOrderSubmitCancellationRequest) 和 [FulfillmentOrderRequestStatus](https://shopify.dev/docs/api/admin-graphql/latest/enums/FulfillmentOrderRequestStatus) 区分提交、接受和拒绝 | `wms.cancel_requested` 进入等待。`requestStatus = CANCELLATION_REQUESTED` 不能触发停发确认 |
| 现在还能拦件吗 | [ShipBob 订单集成指南](https://developer.shipbob.com/v2.0/guides/build-orders-integration)给出了拣货后的取消限制 | 模拟端的 `locked` 是本实验定义的临时锁定，`picked` 和 `shipped` 需要转交退货处理。不同仓库的真实截止条件要分别接入 |
| 店铺说已取消，意味着什么 | Shopify [orderCancel](https://shopify.dev/docs/api/admin-graphql/latest/mutations/orderCancel) 返回异步作业 | 本地商家作业和实际货件各有状态。客户请求撤单时，先确认仓库已停止，再取消商家订单。商家单侧写入由外部事件独立模拟 |
| 钱是否真的退了 | [refundCreate](https://shopify.dev/docs/api/admin-graphql/latest/mutations/refundCreate) 对重试使用幂等键，[Refund 对象](https://shopify.dev/docs/api/admin-graphql/latest/objects/Refund)要求再看交易状态 | 单独核对原交易、币种、入账、在途、失败。订单取消不隐含第二笔退款。只有确认到账才计入累计完成额 |
| 钱包换了支付凭证怎么办 | [ChatGPT Wallet 官方说明](https://help.openai.com/en/articles/20001654-making-purchases-with-chatgpt-wallet)介绍授权后的支付令牌，取消及退款交给商家处理 | `rotate` 只递增模拟支付凭证的版本号。凭证不参加交易匹配，不保存卡号或令牌。这里没有测到实际商家系统的失配率 |
| 两次请求之间有人改了预约 | [Google Calendar 版本控制](https://developers.google.com/workspace/calendar/api/guides/version-resources)支持按 ETag 有条件更新 | 模拟端用自己的资源修订号。换 UID 的链、客户记录、提醒服务分别建模，不把换 UID 说成所有日历都这样工作 |

## 查看全部步骤

```sh
python3 -m roamloop_reconcile wire order
python3 -m roamloop_reconcile demo merchant-race
python3 -m roamloop_reconcile demo last-inch
python3 -m experiments.study --emit-case warehouse_first.after_final_read | python3 -m roamloop_reconcile compare -
```

`wire` 将公开回放中的已提交动作投影成示意数据。`buyer_snapshot` 给出 `get_order` 的结构化部分，只呈现商家侧已提交的撤单和已结算退款。示例没有同步仓库物流到买方渠道，因此物流事件列表始终为空。`provider_reads` 分开展示履约请求、模拟物理状态和支付交易。`writes` 展示操作名、示意变量和部分回执。单笔原交易的沙盒编号映射到一个稳定的数字 GID。输入金额按最小单位计算，向商家展示变量时才按支持的币种换算为十进制字符串。

真实 Shopify 的认证、能力协商、全字段校验、税费、运费、折扣、库存、拆包、多次扣款、汇率和原路退款时效均未接入。这里没有模拟钱包服务商签发令牌，也没有把 `orderCancel` 当成退款凭证。仓库和通知使用本实验的抽象契约。服务方支持的幂等保留期和单资源条件写在真实系统中要逐项确认。

`wire.hook_event(headers, payload, order_id=701)` 只供构造样本使用，保留事件及投递编号，丢弃快照中的其他内容。它不监听网络，也不作签名认证。不要把它接到公网。`orders/delete` 在这个最小模拟器里同样只提示回查，暂未覆盖真实订单删除流程。重试按给定事件表出现，逻辑时钟的一拍不等于 Shopify 的五秒或四小时。

## 最后一次检查之后

用两种时间安排重放同一撤单。

1. 发货已排队，商家先改订单，处理程序随后取走指令。读取商家最新状态可以拦截旧指令。
2. 处理程序完成最后一次检查，商家才改订单，仓库还不知道。仓库本地版本没有变化，旧指令仍能通过。同一幂等键可以避免重复执行。它撤不回第一次出库。

对照 `warehouse_first.after_final_read` 把停止放行写到仓库，再由商家确认。仓库在受理旧指令时能检查自己的修订号，因而拒绝出库。这里改变了接入条件。若仓库只提供异步申请、没有最后放行权或货物已离库，这个结论不能照搬。预约提醒也遵循同一条件。自有队列可在交付前再核对，外包队列若还未收到撤回仍然可能发送。
