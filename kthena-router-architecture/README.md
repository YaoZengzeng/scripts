# Kthena Router 架构审视

**2026-12-31 · [volcano-sh/kthena @ 3dd7e25d](https://github.com/volcano-sh/kthena/tree/3dd7e25ddd558da853ac47e68a28cb078bfa288b)**

面向 Router 维护者。覆盖资源同步、请求准入、调度、代理、缓存、计量和退出；不评价推理引擎自身性能。所有结论针对上述快照，不代表已发布版本。下文源码路径默认相对于 `pkg/kthena-router/`。

## 结论：先修行为边界，不急于拆服务

**优先解决两件事：让已生效的路由配置与限流状态一致；让 PD 调度在有可用组合时不误报无后端。** 前者会让一次正确的配置更新无法恢复流量，后者会在部分后端失效时放大不可用范围。两者都不需要重写调度框架。

更长期的问题是，Router 在不同位置分别决定了“请求被选中”“请求已成功”“请求用了多少资源”。一次重试就能让 Sticky、访问日志、缓存和公平调度对同一请求给出不同的答案。建议先统一请求结果，再考虑拆分 `router.go`。

| 优先级 | 问题及影响条件 | 证据 | 维护动作 |
|---|---|---|---|
| P1 | 限流字段删除未生效；连续更新可能由旧回调覆盖新值 | Handler + 受控回调顺序 | 先解决单路由，明确同名模型的归属规则 |
| P1 | PD 前五名均无法配对，第六名可用却返回调度失败 | 真实 Store/Scheduler + 固定评分 | 复审 [#1942](https://github.com/volcano-sh/kthena/pull/1942) |
| P1（启用时） | PD 请求有输出，Fairness 历史用量仍为零 | 真实代理循环 + 模拟 Connector | 复审 [#2020](https://github.com/volcano-sh/kthena/pull/2020) |
| P2 | 重试成功后 Sticky 仍指向失败的第一组 | 两次尝试 + 内存绑定 | 复审 [#2318](https://github.com/volcano-sh/kthena/pull/2318) |
| P2 | 外部提供方不存在，404 仍触发会话完成记录 | Handler + 记录调用的 Store | 分开“已响应”和“成功完成” |
| P2 | 最后一条路由删除后，较早到达的请求能重新创建孤立队列 | 确定性 Store 调用时序 | 队列注册与路由生命周期一起管理 |
| 按规模处理 | KV 索引全量清理、逐 Pod 唤醒全部队列、重复评分查询 | 微基准与静态调用链 | 先测尾延迟及信号扇出，再选优化 |

P1 表示应优先排入相关功能的维护计划，不代表线上事故等级。P2 表示特定路径的状态偏差或资源残留。**实验说明行为可以发生，不说明线上发生率。** 详见 [问题与修复边界](findings.md)、[性能与演进顺序](performance.md)、[实验记录](experiments.md)。

## 1. 运行时架构

```mermaid
flowchart TB
  K["Kubernetes informer / workqueue"] --> S["Store：路由、模型、Pod、Profile"]
  F["文件源：整批解析后逐项应用"] --> S
  S -->|事件与引用变化| C["PluginChainManager"]
  S -->|路由事件| L["按模型名保存的限流器"]
  S -->|Pod 指标、模型、在途数| Q["按请求模型名排队"]
  H["默认监听 / Gateway"] --> R["Handler：解析、估算、限流"]
  B["Batch worker 内部派发"] --> R
  L -.-> R
  R -->|不排队| M["doLoadbalance：选择目标"]
  R -->|Fairness 或 Session Boost| Q --> M
  S -.-> M
  M -->|外部提供方| E["Provider Adapter"]
  M -->|ModelServer / InferencePool| A["获取插件链、过滤和评分"]
  C -.-> A
  I["Runtime KV 事件 → Redis / 内存索引"] -.-> A
  A --> U["单 Pod 重试 / PD 配对重试"]
  U --> P["成功候选的 PostHooks"]
  U --> O["响应、访问日志、用量"]
  E --> O
```

图中实线为主要数据或事件流，虚线为读取依赖。模型列表和 Batch 管理 API 在普通推理解析前分流；Batch 的**每行推理**通过内部 Gin 管线重新使用 Handler，不等同于再次走一个外部监听器。见 [服务入口](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/cmd/kthena-router/app/server.go#L109-L178)、[Batch 管线](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/cmd/kthena-router/app/batch.go#L75-L123)、[Handler](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L474-L637)。

### 哪些边界不能混为一谈

| 状态 | 所属范围 | 创建或更新时点 | 评审应追问 |
|---|---|---|---|
| 资源对象 | namespace/name | informer 或文件同步 | 同名替换、删除、改名是否清掉旧派生状态？ |
| 等待队列 | 当前 Router 内的请求模型名，含 LoRA 别名 | 首次入队 | 该模型还有路由吗？排队时是否已知最终后端？ |
| 公平用量 | 当前进程内的用户 × 请求模型 | 代理完成后 | PD、外部提供方和单 Pod 是否按相同口径记一次？ |
| 会话绑定 | ModelServer 身份 × 会话键 | 当前在调度后、代理前 | 绑定指向选中者还是实际服务者？ |
| 调度链 | 全局或 namespace/Profile 的某一代 | 构建、替换、在途引用归零 | 同一请求的后置钩子是否使用原链？ |
| 在途请求 | Router 副本与 Pod 实例 | 每次上游尝试 | 本地即时值与远端采样是否被当成强一致配额？ |
| KV 所有权 | 引擎模型、块、拥有者及有效时间 | Runtime 事件、重连快照、GC | Pod 重启和临时不可用能否区分？ |

## 2. 从配置到请求：哪些设计应保留

**两种资源源应继续共用数据面。** 启动时先注册 Router 回调，再启动控制器或文件源。控制器同步后 Store 开始运行，随后启动 Batch 和监听器。文件源先解析整批内容，解析失败保留上次有效配置；`apply` 则逐项更新 Route、Secret、Provider 等，不保证并发读者看到同一代资源。不能把“整批校验”写成“原子切换”。如果实际出现热更新窗口内短暂找不到依赖，先测跨资源可见性，再决定是否为路由视图引入代际快照。参见 [file sync](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/filesource/source.go#L148-L177)、[apply](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/filesource/source.go#L364-L428)。

**队列不是路由决策。** `HasModel` 在解析后读取，限流先于排队，`MatchModelTarget` 在直接转发或出队后才执行。直接模式允许走 HTTPRoute/InferencePool；开启排队时，没有已注册模型的请求会提前返回 404。这个差异在当前代码中有明确说明，不能把它当作简单的条件分支错误。外部提供方不经本地 Pod 评分。见 [分流与选择](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L596-L812)。

**保留按请求持有 Profile 链的方式。** `AcquireProfile` 缺省选全局链；显式引用查不到可用链时不会静默改走全局。已有可用链而新配置构建失败时，管理器记录错误但仍可返回旧链。这与首次构建失败不同。替换后旧链等在途引用归零才关闭，避免长流式请求使用新一代的 PostHook。建议暴露“期望版本、实际服务版本、最近构建结果”，而不是仅显示对象存在。见 [构建与提交](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugin_chain_manager.go#L269-L310)、[获取链](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugin_chain_manager.go#L381-L423)、[延迟退役](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugin_chain.go#L71-L98)。

**保留不同阶段的超时语义。** 队列超时控制等待准入；普通代理的计时器覆盖连接到响应头，不是整个流的时长。NIXL Prefill 必须读取正文中的传输元数据，因此其预算包含读正文。不能用同一个全程超时替代这三者。退出时要先停止接收并等待监听器和请求处理函数，再处理 Batch 交还和跨副本计数撤回；不要在开始排空时先停队列。见 [代理计时](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/router/router.go#L1754-L1792)、[NIXL](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/connectors/nixl.go#L137-L170)、[退出顺序](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/cmd/kthena-router/app/server.go#L148-L205)。

## 3. 维护决策

1. **先保证派生状态最终正确。** 在 ModelRoute 的更新和删除路径上验证旧值移除、回调乱序、同名多路由、队列重建四个条件。优先在已有 PR 加用例，而不是再做同题实现。
2. **把候选、尝试和完成分开。** 先用现有 PD 相关 PR 解决误拒和记账，再统一成功索引、用量来源与会话完成信号。不要强行把外部提供方也抽象成 Pod。
3. **性能改动要有规模条件。** KV 内存模式先看 GC 与尾延迟的时间相关性；多模型场景先量化队列扫描；小规模单模型场景不要先改排序或引入额外常驻组件。

本次未修改 Kthena 源码、未发布上游评论或 PR。文中的 PR 是审视时的关联工作，链接不代表方案已合并或已经完整解决问题。
