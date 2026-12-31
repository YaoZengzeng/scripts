# 性能边界与演进顺序

[返回总览](README.md) · [实验记录与复现](experiments.md)

**按部署形态选择优化对象。** 内存 KV 大索引先看清理时的锁等待；多模型 Session Boost 先看跨模型唤醒；PD + Redis 先数每个请求做了几次索引查询。单独一个 Top-N 函数的耗时不能解释端到端 TTFT。

## 1. KV Cache：本地查询消除了网络往返，却没有消除排队

`prefix-cache` 根据路由器观察到的成功请求维护前缀亲和性，`kvcache-aware` 依据推理实例发来的块所有权评分。前者命中不等于后者命中，后者也不能保证真正进入引擎时块仍在。不要把插件匹配比例当作引擎实际复用率。

内存模式下，每代链有独立的[订阅标识](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_subscription.go#L189-L223)。订阅者[筛选 Pod](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_subscription.go#L253-L303)，按 Profile 缩小实际目标；同一 owner 的新流[等待旧流完成清理](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_subscription.go#L372-L398)。这解决了旧流清掉新流数据的一类问题，但重建期间两代链可以同时占用内存和连接。规划资源时应看活跃链数和各链实际覆盖的 owner，而非只看 Pod 总数。

### 观察：全量 GC 与评分共享读写锁

[Apply](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_memory_index.go#L130-L159) 持写锁，`GetBlockOwners` 持读锁，[每小时 GC](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_memory_index.go#L395-L439) 持写锁遍历全部所有权。即便没有任何过期项，也需要检查每条记录。达到每 Pod 容量上限时，[批量淘汰](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_memory_index.go#L230-L282) 还会遍历 owner 集合、统计时间戳、排序并删除。容量上限约束的是块数，不是延迟上限。

| 单模型、单 owner、全部有效 | 每次扫描耗时中位数 | 计时段分配 |
|---|---:|---:|
| 10,000 块 | 1.61 ms | 0 B/op |
| 100,000 块 | 44.24 ms | 0 B/op |

这里测量的是**完整扫描**，没有并发查询。请求若恰好撞上写锁，会等待剩余临界区；不是每个请求都增加 44 ms。也不能按这两个点外推百万块。低频停顿可能被长时间窗口的 P99 掩盖，应对齐 GC 起止时间、查询等待、事件积压和同窗口 TTFT。

**推荐验证 [#2625](https://github.com/volcano-sh/kthena/pull/2625) 的顺序**：先证明分批释放锁没有改变结果，再比较等待分布。让 B 在两批之间重新上线，用保留原始时间戳的快照向 A 已有的 hash 添加旧块。若 GC 使用整轮开始时的 live 集合，可能把刚恢复的有效所有权删掉。必须断言 B 的实际前缀查找结果，不能只看正反索引是否一致。这个用例针对分批方案，不是本次在主线复现的故障。

### 观察：复用了块哈希，不代表复用了索引查找

[Score](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_aware.go#L412-L481) 在请求上下文保存计算后的 block hashes，但每次评分仍执行 `queryBlocks`。非 Sticky 的 PD 路径先评一次 Decode，再对最多五批可评分的 Prefill 分别调用评分链。若该插件启用、哈希非空且查询均未被短路，单次调度可进入该插件的查询路径 **1 + 5 次**。这不是六次分词，也不意味着每个请求固定有六次 Redis 往返。

- [Redis](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_aware.go#L496-L567)：一次 pipeline 批量读取多个块。先量化同请求、同引擎模型、同 hash 的重复查找比例；若显著，考虑请求内复用原始所有权，再按当前候选、启动时间和阶段过滤。不要缓存首次过滤后的 Pod 集合给下一阶段。
- **取消链**：`framework.Context` 有请求上下文，但 `queryRedisForBlocks` 使用独立的 `context.Background()` 和 5 秒上限。客户端断开不会通过该上下文直接取消本次查找。建议传递请求上下文并保留本地上限，同时避免把主动取消当成 Redis 失败计入熔断。实际等待受客户端配置、连接状态和熔断器影响，不能把上限当作延迟实测值。
- **观测误差**：同一段计时包住两种后端，成功都调用 `RecordKVCacheRedisDuration`，失败都使用 `StageRedis`。[指标定义](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/metrics/metrics.go#L330-L355) 却描述为 Redis 查询。内存模式也会产生该指标。建议新增按 `memory|redis` 区分的索引查询指标，先迁移看板再处理旧指标；不要添加 Pod、会话或请求 ID 标签。

## 2. Session Boost：一次局部变化会检查多少无关队列

Store 在[每个 Pod 刷新指标和模型后](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L666-L708) 都可能调用[全队列扫描](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L1000-L1014)。设本轮有 `S` 次成功信号、`Q` 个已注册队列，仅遍历就有 `S × Q` 次队列检查。`RecheckBackpressure` 检查空堆并合并通知，减少实际出队次数，但没有省去遍历。

| 已注册空队列 | 一次完整扫描中位数 |
|---:|---:|
| 1 | 33.14 ns |
| 100 | 2.34 µs |
| 1,000 | 29.50 µs |

这是空队列快路径。非空时还要[解析可用后端](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L889-L975)、按模型与别名筛选并检查容量。一个同名模型可以有不同的 URI、Header 和权重规则；队列统计的是可路由后端的并集，不保证最终选中的后端有空位。**扫描效率和目标隔离是两个问题**，不能靠加大并发上限解决。

建议先计数“扫描队列、持有等待请求、收到唤醒、实际准入”四个阶段。空队列多时优先尝试只索引非空队列，并验证从零变为非零不能漏唤醒。进一步按 Pod 反向定位队列则必须处理 LoRA、权重变化和解绑，复杂度更高。不要退回到整轮抓取完成才唤醒，否则最慢 Pod 又会阻塞其他模型。若采用 [#2561](https://github.com/volcano-sh/kthena/pull/2561) 的提前选目标方向，要保证排队后不二次加权抽签，并定义等待期间目标被删除时的响应。

## 3. 排序与准入计量：避免只看局部加速

[TopNPodInfos](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/scheduler_impl.go#L265-L289) 先复制整张分数表并排序，再截断。取前五名的本机中位数为 8 个 Pod **2.97 µs / 264 B**、128 个 Pod **43.89 µs / 2440 B**。适合试验 `N=1` 单次扫描；对 `N=5` 先与当前全排序对照，并检查同分流量分布。PD 若需要在第六名之后寻找有效组合，固定容量堆可能重新引入误拒，不能只对比函数耗时。

另一个低复杂度候选是消除重复估算。[Handler](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L542-L561) 和 [RateLimit](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/filters/ratelimit/ratelimit.go#L112-L141) 各调用一次简单估算器；后者在确认有没有配额之前就进行估算。可以将一次估算值传给限流器，保留失败回退及空输入语义。它和 KV 调度所需的精确 tokenizer 完全不同，不应混用结果。长 Prompt 才值得优先测，尚无端到端收益数据。

## 4. 建议的验证矩阵

| 变更 | 固定条件与对照 | 通过条件 |
|---|---|---|
| 继续寻找合法 PD 对 | 6、32、128 个 Decode；第一可配对排名 1、6、末位或不存在 | 不漏可行组合；不增加实际代理次数上限；全不可用时测评分调用数 |
| 统一完成记录 | 聚合、PD、外部路径；首试成功、换后端成功、全部失败、已写出后取消 | 成功索引、访问日志、Sticky 和用量口径可解释；无重复记账 |
| 内存 GC 分批 | 固定块数、owner 数和事件速率；扫描中并发读写及断线重连 | 无有效块丢失；对比扫描时的读取等待、事件滞后、TTFT |
| 缩小唤醒范围 | 固定抓取次数，分别改变队列数与非空比例 | 无漏唤醒；测 CPU、排队 P99 与 504 比例，同时观察冷门模型 |
| 请求内 KV 复用 | 相同 Prompt、不同 P/D 候选集合与启动时间 | 前后评分一致；测实际查询次数、延迟和额外内存 |

先对齐正确性，再以真实请求分布做并发压测。没有 GPU 推理数据前，不给出吞吐或 TTFT 百分比承诺。
