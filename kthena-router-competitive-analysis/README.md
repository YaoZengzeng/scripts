# Kthena Router 竞品分析

**2026-12-31 · 面向 Kthena 维护者与推理平台选型团队**

阅读路径：[关键机制与源码对照](mechanisms.md) · [产品优先级与对测方案](evaluation.md) · [此前的 Router 架构审视](../kthena-router-architecture/README.md)

## 结论

**最直接的替代者是 llm-d Router，最值得对标的调度机制来自 NVIDIA Dynamo。** 前者可以保留 Kthena ModelServing，只替换请求入口与调度器；后者将缓存复用、已分配的工作量和分阶段调度放在同一个决策过程中。SMG 更适合对标多引擎网关体验，vLLM Production Stack 则给出了复杂策略必须胜过的简单基线。

Kthena 最值得投入的场景是：**在 Kubernetes 上管理多组推理实例，为多轮 Agent 和普通请求共用的资源池提供可解释、可验证的调度。** 现成基础是 ModelServing 分组、SchedulerProfile、Session Boost、运行时 KV 事件与多种 PD 对接方式。短板是这些机制各自在做决定：会话被优先放行，不代表目标 Pod 仍有缓存；缓存命中最高，不代表能最快返回首个 token；挑到一组候选，不代表最终由这组提供服务。

因此，下一步优先让维护者能回答：**“这个请求为什么排在前面、为什么去这个实例、最后节省了多少计算、谁为它多等了多久？”** 不建议先重写代理、扩充协议列表或再增加一个孤立的评分插件。

## 选型速查

| 实际需求 | 优先验证 | 选择理由 | 必须付出的成本或验证项 |
|---|---|---|---|
| 已有 Kthena ModelServing，依赖分组、模型路由、会话优先和多种 PD 后端 | Kthena Router | 不必把现有路由与调度配置翻译成另一套对象；[文件模式](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/user-guide/standalone-router.md)也可复用资源定义 | Fairness 与 Session Boost 互斥；确认重试后绑定与用量归属 |
| 平台已有 Kubernetes Gateway，希望网关团队管入口、推理团队管选 Pod | llm-d Router | 可以使用独立 EPP；不需要代理时也有 [Linked Router](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/docs/linked-router.md) | 明确谁拥有请求体、阶段编排和失败重试；Linked 的分阶段配置仍依赖 Alpha 插件 |
| 长上下文、高前缀复用，冷热实例负载差异大 | NVIDIA Dynamo | [KV 选择器](https://github.com/ai-dynamo/dynamo/blob/d08554e845a2cacbeb876f6b44483704ed9f1b3d/docs/fern/pages/developer-guide/knowledge-base/concepts/system-architecture/kv-aware-routing.md)同时考虑复用和已经分配的工作；同类选择逻辑可以放在不同入口 | 核实引擎事件、负载反馈和后端能力；条件式 PD 仍是实验功能 |
| 业务必须兼容多种 API、流式 gRPC、多引擎及工具调用 | SMG | [网关能力](https://github.com/smg-project/smg/blob/48329c05f9f6b98b9814af4feb9d5aa37c7e7e66/README.md)覆盖 OpenAI、Anthropic、Responses、MCP 等；可按入口协议缩小选型范围 | API 名称相同不保证流式事件、取消、usage 或工具调用语义一致 |
| 主要是 vLLM，已部署 LMCache，希望以少量参数验证缓存调度收益 | vLLM Production Stack Router | [LoadAwareRouter](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/routers/routing_logic.py#L483-L500)用一个负载系数解释缓存与负载的取舍 | 这条路径依赖 LMCache 控制器；不能将不同 routing logic 的能力视为自动组合 |

## 哪些是真正的替代关系

```mermaid
flowchart LR
  C["客户端"] --> K["Kthena Router"]
  C --> G["Gateway / Proxy"]
  G -. "询问目标" .-> E["llm-d EPP 或 Dynamo EPP"]
  G --> W["推理实例"]
  K --> W
  C --> R["其他直连入口：llm-d Linked、Dynamo Frontend、SMG、vLLM Router"]
  R --> W
  M["Kthena ModelServing"] -. "管理生命周期与分组" .-> W
```

图中是可选拓扑，不是推荐把多个 Router 串起来。EPP（Endpoint Picker Plugin）负责选择端点，通常不承担整个响应流。对比 EPP 与一体化代理时，要么只测选点，要么把 EPP 前面的网关一起计入端到端开销。

**Kthena 的控制面已有被保留、而 Router 被替换的现实路径。** [官方集成指南](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/ecosystem/llm-d-router-with-kthena.md)使用 ModelServing 已有标签，让 llm-d Router 发现实例，无需修改 Kthena 控制器。指南基于 llm-d Router v0.10.0，使用模拟器验证；PD 示例仍需手工配置 Decode sidecar 和实验性分组筛选。它证明了接入路径存在，不能证明 GPU 数据传输已验证，也不能证明 ModelRoute、SchedulerProfile、会话状态会自动迁移。

**“我们只需部署一个 Router”不是长期优势。** llm-d 已把 Coordinator 与选点引擎放进同一进程；Dynamo 也提供 Frontend、EPP 和独立选择服务。反过来，Kthena 文件模式支持无集群启动，也不能简单归为只能部署在 Kubernetes 上。真正的切换成本是路由对象、分组拓扑、KV 事件、用量归属和故障恢复语义。

## 维护优先级

| 顺序 | 借鉴对象 | 建议交付物 | 不做什么 |
|---|---|---|---|
| 先修正确性 | SMG 配对约束、llm-d 阶段判定 | 有效 PD 组合搜索；失败、主动跳过、重试成功分开记账 | 不在不可配对的候选上调权重 |
| 然后建立对测能力 | llm-d scheduling capture | 将候选、评分、尝试、实际缓存用量串成可回放的记录 | 不把预测命中当成实际复用 |
| 再验证差异化 | Dynamo 工作量模型、vLLM 简单基线 | 对比缓存收益、排队代价与 Session Boost 对新会话的影响 | 不把命中率作为唯一目标 |
| 需求明确再扩展 | SMG 协议层、Dynamo 条件式 PD | 针对已确认的客户端或引擎做小范围试验 | 不承诺跨引擎统一支持实验能力 |

## 版本与证据边界

取以下默认分支快照，正文链接固定到提交。**这是源码和设计对照，不是横向压测或发布版功能承诺。** 不用 Stars、实现语言、厂商宣传数字推导性能，也不把未找到的能力写作“不支持”。

| 项目 | 快照 | 定位 |
|---|---|---|
| volcano-sh/kthena | [3dd7e25d](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/scheduler_impl.go) | 与上次架构审视相同的基线 |
| llm-d/llm-d-router | [b77a96b6](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/docs/architecture.md) | EPP 与请求编排；原 inference-scheduler 仓库已重定向 |
| ai-dynamo/dynamo | [d08554e8](https://github.com/ai-dynamo/dynamo/blob/d08554e845a2cacbeb876f6b44483704ed9f1b3d/docs/fern/pages/developer-guide/knowledge-base/concepts/system-architecture/kv-aware-routing.md) | 推理运行时中的路由组件，不与整个 Kthena 控制面比较 |
| smg-project/smg | [48329c05](https://github.com/smg-project/smg/blob/48329c05f9f6b98b9814af4feb9d5aa37c7e7e66/README.md) | 独立多引擎网关，不将所有能力归给 SGLang 引擎 |
| vllm-project/production-stack | [405a2fa7](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/routers/routing_logic.py) | `src/vllm_router`，不是 vLLM 引擎内部调度器 |
| kubernetes-sigs/gateway-api-inference-extension | [d9fe48d4](https://github.com/kubernetes-sigs/gateway-api-inference-extension/blob/d9fe48d4f357e167a18f0f8de62fc14dbcb224a4/README.md) | InferencePool 与一致性测试参照；EPP 已迁往 llm-d，不重复计为独立竞品 |
