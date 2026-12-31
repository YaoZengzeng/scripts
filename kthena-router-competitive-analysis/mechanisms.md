# 同一条请求，五种 Router 怎么处理

[返回总览](README.md) · [对测与验收](evaluation.md)

设想一次 Agent 工具调用刚结束，下一轮带回很长的相同上下文。原实例 A 的 KV 缓存很热，但它也最忙；空闲实例 B 只缓存了公共系统提示。另一个租户刚发起第一轮请求。这个例子能区分四种容易混淆的能力：谁先执行、去哪执行、是否拆分执行、如何知道决策有效。

## 1. 谁先执行：会话优先不等于会话粘性

| 实现 | 决策对象 | 在例子里的意义 |
|---|---|---|
| Kthena [Session Boost](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/user-guide/session-boost.md) | 按模型排队，最近完成的会话优先；可设置释放槽位后的等待窗口 | 工具快速返回时有机会抢在新会话之前；即使没有后续请求，启用窗口也会推迟其他请求。它不保证选到 A |
| Kthena [Fairness](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/user-guide/fairness-scheduling.md) | 按用户和模型统计窗口内加权输入、输出 token 和请求数，低用量优先 | 新用户可能先被服务；与 Boost 互斥，不能靠同时开启两个开关获得公平的会话加速 |
| llm-d [Weighted Fair Share](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/pkg/epp/framework/plugins/flowcontrol/fairness/weightedfairshare/weightedfairshare.go#L210-L280) | 同一优先级带内，选择虚拟服务量最小的流；流结束按请求和 token 成本除以权重记账 | 可表达租户份额；新流不积攒闲置期额度。[流控默认关闭](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/docs/architecture.md#L428-L435)，不是开箱即有的保证 |
| Dynamo [QueueLane](https://github.com/ai-dynamo/dynamo/blob/d08554e845a2cacbeb876f6b44483704ed9f1b3d/lib/router/admission/src/queue.rs#L24-L53) | 区分共享、按键、固定目标和亲和队列，区分容量阻塞与门控阻塞 | A 满载时，被 A 约束的请求可以只挡住所在队列。隔离队头阻塞不等于保证跨租户份额 |
| SMG [准入中间件](https://github.com/smg-project/smg/blob/48329c05f9f6b98b9814af4feb9d5aa37c7e7e66/model_gateway/src/middleware/scheduler/admission.rs#L30-L108) | 解析租户后限制请求可用的优先级，再执行准入 | 防止客户端单方面把请求提到更高等级；还要看[流式响应的许可释放时间](https://github.com/smg-project/smg/blob/48329c05f9f6b98b9814af4feb9d5aa37c7e7e66/model_gateway/src/middleware/scheduler/admission.rs#L152-L160) |
| Production Stack [SessionRouter](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/routers/routing_logic.py#L247-L283) | 有会话键走哈希环，否则按 QPS 选点 | 解决请求去哪里，而不是谁先出队；不能直接拿它与 Boost 比排队延迟 |

**建议：先在租户之间决定份额，再在租户内部奖励短间隔的后续请求。** 首版只在现有 Fairness 的同等优先级内做有界调整，保留默认 FIFO；用最大等待时间限制插队。要先明确这是可选的新策略，因为同一用户内按会话重排会改变现有 FIFO 契约。多副本下同时报告每个副本与全局的实际份额，局部公平并不自动相加为全局公平。

## 2. 去哪执行：缓存命中率与剩余工作量

### Kthena：先把每个信号变成分数

[KV 插件](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_aware.go#L698-L759)统计从起点连续命中的块数，除以总块数后乘 100 取整数；[调度器](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/scheduler_impl.go#L207-L245)对插件分数乘权重求和。[LeastLatency](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/least_latency.go#L109-L148)按本轮候选的 TTFT、TPOT 极值做归一化，无可用延迟的实例获得最高分。这有利于冷启动探索，但也意味着换一个候选集合，同一实例的相对分数可能改变。以下只讨论走评分阶段的请求；[有效的 PD Sticky 绑定](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/scheduler_impl.go#L89-L124)可以提前返回。

**一个可手算的边界。** 设两实例恰有 10 个完整块，A 命中 9 个，B 命中 3 个。另一个插件给 A、B 的分数分别为 20、80，无其他项。这里的负载分是人为输入，不是对某个插件的实测。

| KV 权重 : 另一插件权重 | A | B | 选点 |
|---|---:|---:|---|
| 2 : 1 | 200 | 140 | A |
| 1 : 1 | 110 | 110 | 平分，不能断言选 A |
| 1 : 2 | 130 | 190 | B |

如果改成 100 个完整块，仍分别命中 90% 和 30%，其他输入不变，则分数不变，但选择 A 多复用的是 **60 块而非 6 块**。这不证明 A 一定更快；它说明仅凭比例和固定权重，无法表达多复用这些块究竟值不值得等。实际收益还与引擎批处理、块所在层级、传输和排队有关。

### 其他实现怎样处理同一矛盾

| 方案 | 关键机制 | Kthena 可借鉴的部分 |
|---|---|---|
| [Dynamo 默认评分器](https://github.com/ai-dynamo/dynamo/blob/d08554e845a2cacbeb876f6b44483704ed9f1b3d/lib/router/plugins/builtin/src/default/scorer.rs#L139-L190) | 用块表示工作量；缓存抵扣、活跃 Prefill、Decode 成本及可选活跃请求项共同影响代价。不同缓存层可用不同权重，繁忙时可衰减命中收益 | 分开记录“能复用多少”和“当前需等多少工作”；先保留各项原始量，不把代价单位误写成毫秒 |
| [llm-d 精确前缀生产者](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/pkg/epp/framework/plugins/requesthandling/dataproducer/preciseprefixcache/README.md) | 将匹配块数、总块数、块大小与分层信息交给消费者；精确与近似数据源可显式并存 | 分离事实采集和策略评分。两个候选策略读取同一份请求快照，而不是分别分词、查索引 |
| [SMG CacheAware](https://github.com/smg-project/smg/blob/48329c05f9f6b98b9814af4feb9d5aa37c7e7e66/model_gateway/src/policies/cache_aware.rs#L1458-L1490) | 按索引类型分支；非 Hash 路径可先检测 KV 压力失衡，再选择事件索引或本地树；[压力检查](https://github.com/smg-project/smg/blob/48329c05f9f6b98b9814af4feb9d5aa37c7e7e66/model_gateway/src/policies/cache_aware.rs#L651-L672)包含绝对阈值与池内差值 | 对过载候选做显式保护，并记录触发原因；不要把一个分支的阈值推广至所有索引模式 |
| [Production Stack LoadAware](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/routers/routing_logic.py#L553-L583) | 匹配 token 比例减去 `β × 相对负载`，相对负载以池均值为中心；[查询失败或无有效结果](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/routers/routing_logic.py#L773-L848)可回退到会话哈希或低 QPS | 用单参数策略做强基线，证明新增复杂度的边际收益。不要仅依据[组件 README](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/README.md)判断实现范围 |

再用相同的 90% 和 30% 命中比例。若 Production Stack 的两个负载输入是 15、5，均值 10，相对负载为 +0.5、−0.5。A 与 B 的分差是 `0.6 − β`，理论分界点为 `β = 0.6`。这是一个便于解释的对照；**不同系统的权重、量纲和采样时间都不同，不能直接互抄参数。**

### 索引成本：去掉 Redis 不等于去掉通信

Kthena [Redis 与内存模式](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/user-guide/kvcache-aware.md)的成本分布不同。内存模式下，每个 Router 从每个相关 Runtime 拉取快照和事件，断开后再同步。若 R 个副本都覆盖 P 个 Pod，每个副本只有一套对应订阅，稳态约有 `R × P` 条流；4 个副本、256 个 Pod 就是 1,024 条流。这是连接数推导，不是实测吞吐。Redis 模式则需关注请求路径查询、批量操作和共享服务尾延迟。

对比时应分三组：路由历史预测、真实引擎事件、本次事件缺失或滞后。[Dynamo](https://github.com/ai-dynamo/dynamo/blob/d08554e845a2cacbeb876f6b44483704ed9f1b3d/docs/fern/pages/developer-guide/knowledge-base/concepts/system-architecture/kv-aware-routing.md)明确区分主动关闭事件以启动预测与没有收到事件的负载评分；不能把两者合并成“无事件”。查看同一请求在重连期间的选点和实际复用，比单独比较索引查询耗时更有意义。

## 3. 是否拆分执行：先判可行，再谈收益

**场景 A：每个实例都 Ready，组合却不可用。** Kthena [先排 Decode 再找组内 Prefill](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/scheduler_impl.go#L123-L158)。在[已复现的六实例场景](../kthena-router-architecture/experiments.md)中，只有第六名可配对，前五名截断导致误拒。SMG 的 [PdPairing](https://github.com/smg-project/smg/blob/48329c05f9f6b98b9814af4feb9d5aa37c7e7e66/crates/worker/src/pd/pairing.rs#L1-L20)说明了另一个维度：运行时、传输、KV 布局和版本兼容。宽松模式拒绝已知冲突，严格模式还约束缺失信息与版本差异。

这两类检查不能替代彼此。ServingGroup 回答“允许与谁配合”，传输描述回答“技术上能否交接”。建议先按分组与兼容性缩小范围，按得分向后搜索，限制**返回的有效组合数**而不是**检查的 Decode 数**。只在元数据足够时启用严格兼容检查；先统计会被拒绝的组合及原因，否则旧集群升级可能突然失去全部候选。

**场景 B：不需要远端 Prefill，还是找不到 Prefill？** llm-d 的 [DisaggProfileHandler](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/pkg/epp/framework/plugins/scheduling/profilehandler/disagg/disagg_profile_handler.go#L56-L95)支持阶段顺序和前一阶段端点传递，并特意区分主动跳过与调度失败。[分离式服务文档](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/docs/disaggregation.md#L169-L211)还覆盖 Encode 阶段；不要把该路径的 sidecar 要求套用到所有 Linked 部署。Production Stack 也有[两次客户端请求和单次内部编排](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/routers/routing_logic.py#L1075-L1133)两种不同接口，不能只写“支持 PD”。

**场景 C：长上下文只有很短的未命中尾部。** [Dynamo 条件式 PD](https://github.com/ai-dynamo/dynamo/blob/d08554e845a2cacbeb876f6b44483704ed9f1b3d/docs/fern/pages/developer-guide/advanced-customizations/conditional-disaggregation.md)可根据 Decode 端剩余输入长度、占比或负载决定是否就地预填充。该功能标为实验性；文档列出 vLLM 事件要求、SGLang 限制及跳过 Prefill 排队的影响。Kthena [Connector 注册](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/connectors/factory.go#L50-L57)涉及多种引擎路径，不应把其中一种引擎能就地执行推广到所有后端。只有在能力显式声明、不会绕开准入、Decode 不繁忙时，才值得进行小流量试验。

## 4. 最后如何知道决策有效

Kthena [访问日志](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/reference/router-access-log-fields.md)已有最后一次尝试的 Pod、可选上游输入与实际缓存 token。[llm-d scheduling capture](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/docs/scheduling_capture.md)进一步按决策和 Profile 记录候选、选中者、预测与实际值，并可离线分析。它也有边界：没有选出端点的尝试不进入记录，流式请求可能缺 usage，PD 的 Decode 计数可能包含接收的块。

建议 Kthena 沿用现有日志作为最终结果，不在常规访问日志中展开每个候选。增加限时采样的决策记录，用 `request_id + attempt + stage` 关联。**未选出后端也应保留失败原因，未报告 usage 必须区别于实际命中为零。** 这是比较不同策略前最值得补齐的数据。
