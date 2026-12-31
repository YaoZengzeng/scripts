# 六个需要明确行为契约的地方

[返回总览](README.md) · [实验条件与结果](experiments.md)

以下以同一主线快照为准。标注“复现”的是受控用例观察到的现象；“推断”是由调用链推导的影响；“建议”不是现有实现。优先级依据是影响范围、是否会持续、能否自行恢复，而不是代码复杂度。

## 1. P1 · 限流器不能依赖事件到达顺序决定最终配置

**复现 A：移除整个 `spec.rateLimit` 后，旧限流仍生效。** 同一条路由、同一个请求，最初限制每小时 1 个输入 token，返回 429；用新对象将字段置空，等回调执行完再请求，仍是 429。删除并按无配额配置重建后返回 404。实验刻意未注册目标 ModelServer，404 是已穿过限流、进入后端查找的对照，不是正常推理成功。

**复现 B：两次配置都不为空也会回退。** 先将 A（1 token）写入 Store，暂缓它的回调；再写 B（1000 tokens），让 B 回调先完成。这时请求穿过限流，放行旧回调后同一请求再次被 429 拒绝。用通道控制次序，无需依赖随机调度。这不是 Go 内存数据竞争，而是业务事件顺序与派生状态发布顺序不同。

| 层次 | 源码证据 | 为什么当前保护不够 |
|---|---|---|
| 资源输入 | [控制器](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/controller/modelroute_controller.go#L127-L148)、[文件源](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/filesource/source.go#L364-L378) | 都会更新 Store，并非每次更新都先发一次删除 |
| 事件分发 | [Store 更新](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L1746-L1763)、[回调](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L2360-L2372) | 每个回调独立启动 goroutine，控制器按资源串行不等于消费者有序 |
| 限流状态 | [注册回调](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L239-L256)、[Limiter](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/filters/ratelimit/ratelimit.go#L163-L256) | 空配置直接返回；锁和 DeepEqual 保证单次写入互斥、重复配置幂等，却不知道哪次更新更新鲜 |

**建议分两步处理。** 先让单路由删除整个配置的行为与删除某个限流维度保持一致。复审 [#1506](https://github.com/volcano-sh/kthena/pull/1506)、[#1709](https://github.com/volcano-sh/kthena/pull/1709) 时再加乱序用例，不应假定修掉 nil 分支就修掉了顺序问题。

长期按受影响的模型键合并通知，由消费者读取最新有效配置再更新限流器；同一键只允许一个发布者。模型改名要通知旧键和新键。若同一模型名允许多条路由，须先决定它们共享配额、强制配置相同，还是按匹配路由隔离。最后一种会改变“先限流、后匹配”的顺序，不能作为小修偷偷引入。避免持有路由锁做 Redis 初始化。

**验收**：有值→无值、移除单一维度、A→B 回调反序、同键删除再创建、同名路由删除其一、仅元数据刷新不重置配额。以真实请求结果断言，不只检查 Map 中是否有键。

## 2. P1 · PD 的重试上限不应成为可行性搜索上限

**复现**：六个 Decode 分属六组，前五个各得 10 分但均无可用 Prefill；第六个 1 分，有唯一匹配的 Prefill。真实调度器返回 `no valid prefill-decode pod pairs found`。只把第六个分数改为 20 即成功，资源集合未变化。测试使用固定评分插件，证明的是算法边界，不是默认插件的发生频率。

1. [Store 获取 Decode](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L1458-L1480) 排除 draining Pod，但不保证存在可用 Prefill。
2. [调度器](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/scheduler_impl.go#L122-L161) 先限制 Decode 数量，再逐个取同组 Prefill，过滤、评分、取最佳项。候选被跳过后不补位。
3. [Router](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L904-L916) 将调度错误映射为 503。实验直接观测调度错误，HTTP 状态来自源码。

**建议**：保持最多尝试五个有效组合，不要求仅检查五个 Decode。先按原有分数顺序继续寻找可行组合，收够即停。注意重复 Decode 可能属于同组；在确认过滤和评分不依赖候选上下文前，不要按组盲目缓存结果。比“返回五个”更重要的是验证首个可用组合不被丢掉、全部不可用时开销可控。关联 [#1942](https://github.com/volcano-sh/kthena/pull/1942)。

## 3. P1 · PD 输出计量没有进入公平调度的历史窗口

**复现**：设置用户和请求模型，模拟第一组失败、第二组成功并返回 10 个输出 token。代理成功返回后，Store 的 `GetTokenCount` 和 `GetRequestCount` 均为 0。测试直接调用 PD 代理，未模拟完整排队等待时间。

| 代理路径 | 输出限流与指标 | 公平用量 |
|---|---|---|
| [聚合推理](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L1344-L1367) | 收到有效 usage 时更新 | 用户和模型非空时写入 prompt/completion |
| [外部提供方](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L1445-L1472) | 经 Adapter 解析有效 usage 后更新 | 与聚合相同 |
| [PD](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L1893-L1940) | Connector 返回输出数，更新限流和指标 | 成功分支没有 `UpdateTokenCount` |

[公平优先级](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/fairness_queue.go#L125-L143) 依赖这个历史窗口，因此已在监控中计量，不等于下次排队会考虑这笔消耗。纯 PD 模型中，重度用户的历史用量可能与新用户无法区分。未开启 Fairness 时不能把它描述成实际的排队偏差。

**建议**：先在 PD 成功出口按用户与**请求模型名**记一次，明确输入 token 来自精确 usage 还是入口估算。缺失不等于测得零；多次尝试、流式分片和中途取消不能重复记完整用量。用同一用户相同模型验证“第一次失败、第二次成功，只增加一次请求”；再让两个用户请求数相同、token 不同，观察下一次竞争的排序。关联 [#2020](https://github.com/volcano-sh/kthena/pull/2020)。

## 4. P2 · Sticky 记录首选，缓存后置钩子记录成功候选

**复现**：按生产代码顺序先调用绑定，再执行 PD 重试。第一组 `p1/d1` 失败，第二组 `p2/d2` 成功，内存绑定仍是 `p1/d1`。实验使用真实绑定和代理循环，模拟 Connector，没有运行完整的第二轮推理。

当前 [绑定提交](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L1021-L1072) 取下标 0；[聚合重试](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L1244-L1290) 和 PD 重试成功时用 `i` 调用 [Prefix Cache 后置钩子](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/prefix_cache.go#L231-L248)。下次若失败候选仍通过过滤，Sticky 会跳过评分并仅保留该候选。**瞬时失败不会自动使 Pod 从 Store 消失。**

**建议**：区分首次调度意向与最终有效绑定。以实际服务的候选为准；完全失败不刷新错误绑定。若必须在流式响应完成前支持并发后续轮次，应明确暂定绑定何时转正、何时撤回，且不能让旧请求的迟到清理覆盖新绑定。不要简单移动到流末尾而忽略长流并发。跨 ModelServer 的权重选择不属此问题，[文档](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/user-guide/session-sticky.md#L3-L19) 已明确其范围。关联 [#2318](https://github.com/volcano-sh/kthena/pull/2318)。

## 5. P2 · 已经写出错误响应，不等于完成了可复用的推理

**复现**：开启 Session Boost，发送带会话头的请求。ModelRoute 存在，但引用的 ExternalModelProvider 缺失。Handler 返回 404，仍调用一次 `MarkSessionRequestCompleted`。用例只证明完成标记被调用，不声称测到了缓存命中率下降。

原因是 [外部路径](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L676-L722) 将“已经处理并写回错误”表示为 `nil`，而 [队列出口](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L2085-L2104) 将其解释为“成功推理”。[Store](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L977-L988) 随后按模型更新会话。两种对 `nil` 的解释单独看都合理，组合后却给未执行的请求提供了完成信号。

**建议**：先将“HTTP 是否已处理”和“是否成功服务”分离，再决定外部后端是否适用 Boost。不要只看 `Writer.Written()` 或 HTTP 200，流可能中途失败。覆盖提供方缺失、上游非 2xx、成功与写出后中断四种出口，并验证失败不改变会话最近完成时间。

## 6. P2 · 先查路由、后建队，删除窗口内可能留下空队列

**复现**：按下列顺序执行 Store API，不需要同时运行两个 goroutine 才能表达该交错：

```text
请求 A：HasModel("demo") == true ─────────────────────── Enqueue → 出队 → 释放
控制面：                        删除最后一个 Route，清理当时的队列
结果：  HasModel == false；requestWaitingQueue.Load == true；队列统计为空
```

Handler 的[存在性检查](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L510-L519) 和[实际入队](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L2026-L2044) 之间还有解析、限流和优先级计算。Store [入队时](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L839-L874) 可以创建并启动一个新队列；[删除](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L1862-L1878) 已经完成，未必还有下一次删除。统计接口[仅展示非空队列](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/datastore/store.go#L1015-L1030)。这说明资源可以残留，不等价于每个请求都泄漏。

**建议**：以最后一条路由或别名的消失为队列生命周期终点。让“确认仍有引用 + 注册队列”和“确认最后引用消失 + 摘除队列指针”共享一致性边界，耗时的 `Close`、取消回调和容量检查留在锁外。不要仅在 `Enqueue` 前再调用一次 `HasModel`。还要覆盖立即同名重建，旧清理只能关闭旧实例，不能按名字误关新队列。
