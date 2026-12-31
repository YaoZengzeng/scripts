# 从竞品差异到可验收的改动

[返回总览](README.md) · [源码与机制](mechanisms.md)

以下是**建议执行的实验**，不是已取得的成绩。唯一引用的 Kthena 行为复现来自[同提交的架构审视](../kthena-router-architecture/experiments.md)。先做不消耗 GPU 的正确性与策略筛选，再把候选缩减到值得用真实引擎验证的两三组。

## 第一轮：还是这套 ModelServing，替换入口会怎样？

最先比较 **Kthena Router 与 llm-d Router**。按[已有集成指南](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/ecosystem/llm-d-router-with-kthena.md)复用同一套 ModelServing，先用一个聚合式模型，再加 PD。分两次运行，不能让两个 Router 同时向同一个缓存池打流量。各轮从相同空缓存开始，使用相同预热序列，并轮换先后顺序。

| 迁移对象 | 切换前记录 | 切换后必须验证 |
|---|---|---|
| 服务发现 | namespace、模型别名、版本、Pod UID 与 ServingGroup | 新旧入口看到的就绪端点集合一致；滚动升级不跨错误组 |
| 路由 | ModelRoute 规则、Header、路径、权重、LoRA | 固定请求集命中相同目标集合；带权流量比较分布而非逐条相同 |
| 调度 | SchedulerProfile、分词位置、块大小、缓存事件源 | 默认策略与显式策略分开；核对同一 prompt 实际 token 序列 |
| 会话和限流 | 会话键、绑定范围、用量窗口、拒绝码 | 不假定状态共享。长会话固定入口，确认重试、切换和回退不会重复扣费 |
| PD | P/D 分组、引擎、连接器、sidecar 与端口 | 先在模拟器验选点，再在 GPU 验实际传输、取消、超时和资源释放 |

**上线判断：** 如果平台已经统一使用 Gateway，优先测完整 Gateway + EPP；如果关注替换 Kthena 的单进程路径，另测 [Linked Router](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/docs/linked-router.md)。对照组要使用相同级别的认证、日志、流式返回和重试策略。不要把选点 RPC 耗时拿来与客户端首 token 时间比较。

## 第二轮：把策略收益和实现开销分开

1. **离线决策层。** 固定候选集、就绪状态、缓存与负载快照，分别计算当前加权评分、[单系数负载惩罚](https://github.com/vllm-project/production-stack/blob/405a2fa79992754d31f754c31b1eabb7183a540e/src/vllm_router/routers/routing_logic.py#L539-L583)、剩余工作量估计三个结果。记录选点分歧和敏感参数。回放只能说明在旧状态下是否改变选点，不能推断换策略后缓存会怎样演化。
2. **闭环服务层。** 选取同一模型、权重版本、推理引擎、硬件、并行度、块大小和输出长度；先跑轮询或最少在途基线，再启用各项目推荐策略。保持到达时间序列不变，记录实际到达率。不能共用同一引擎配置的组合单列，不能给出统一排名。
3. **部署成本层。** 统计整个请求路径的 CPU、内存、事件带宽、额外进程和共享服务。单列冷启动到可调度、扩容到索引可用时间。可参考 [Dynamo 仿真流程](https://github.com/ai-dynamo/dynamo/blob/d08554e845a2cacbeb876f6b44483704ed9f1b3d/docs/fern/pages/developer-guide/knowledge-base/concepts/simulation/overview.md)筛选配置，不能把仿真结果当作 GPU 实测。

### 最小工作负载集

下列数值用于生成首轮可重复的合成负载，不是生产容量建议。先用同一基线定出满足业务 SLO 的最大到达率，再让各方案都跑该值的 50%、85%、110%。固定种子并保存实际请求时间表。每档建议预热 5 分钟，采样 15 分钟，至少 3 轮；低频分组样本不足时延长采样，不对少量请求解释 P99。

| 场景 | 最小构造 | 主对照与要验证的判断 |
|---|---|---|
| W0 无共享前缀 | 独立 1K 输入、128 输出；核实模板公共前缀占比 | 所有方案：启用分词与索引后，低复用时多付多少 CPU 与延迟？ |
| W1 热点与长短输入 | 80% 流量复用同一前缀，分别跑 1K、16K 输入；将一个热实例逐步加压 | Kthena、Dynamo、Production Stack：命中优势何时被排队抵消？记录分流点而非仅报平均命中率 |
| W2 Agent 与新用户 | 50% 请求来自 8 轮会话，工具间隔分别为 10 ms、100 ms、2 s；其余为新会话 | Kthena 分开跑关闭、Boost、Boost 加等待窗口、Fairness；再对照 llm-d 加权公平。按首轮和续轮分别报 P99 |
| W3 PD 部分失效 | 6 个 Decode，只有得分第 6 的组具备 Prefill；再让首组在写响应前失败 | Kthena、llm-d、SMG：区分无合法组合、遗漏合法组合、传输失败和成功重试；记录成功组与绑定组 |
| W4 事件与副本扩容 | Router 从 1 扩至 4；固定 Pod 集合，重连一个 Runtime，再滚动替换同名 Pod | Kthena 内存与 Redis 分组；其他实现按事件或预测模式分组。测恢复时间、带宽峰值、失效命中和新旧实例区分 |
| W5 流式取消 | 固定 10% 请求在首 token 后断开；另设连接前失败、响应已写后失败两组 | Kthena 与 SMG：对照许可、在途数、后端取消和重复执行；不能用 HTTP 200 单独判成功 |

### 结果口径

| 指标 | 计算与限制 |
|---|---|
| SLO 有效吞吐 | 同时满足成功、首 token 延迟和输出间隔目标的请求数 / 测量秒数；阈值按业务预先固定。同步列出到达、拒绝、超时和取消数 |
| 首 token 延迟（TTFT） | 从客户端发出到首个有效生成 token，不是收到响应头或空 SSE 事件。分开记录队列、分词、选点、上游等待 |
| 输出延迟 | TPOT 按请求计算 `(末 token 时间 − 首 token 时间) / (输出 token 数 − 1)`，排除不足两个 token 的请求；逐 token 间隔 ITL 另报，不能用 TPOT 代替长停顿 |
| 实际缓存复用率 | 对可比样本求 `Σ实际缓存输入 token / Σ上游输入 token`，同时报告 usage 覆盖率。PD 只用可确认来源的 Prefill 数据，传输到 Decode 的块不能算第二次 |
| 公平与饥饿 | 针对持续有积压的租户，比较加权服务量与目标份额偏差；另报新会话 P99 等待、最长等待和超时率。没有持续需求的租户不计为被亏待 |
| 调度误拒率 | 在测试夹具能独立确认存在合法组合的请求中，因没有选到组合而失败的比例。不要混入容量耗尽或连接失败 |

## 建议拆成三个独立交付

**A. 配对与完成语义。** 先复用[已有问题和关联 PR](../kthena-router-architecture/findings.md)。验收：W3 确定性用例零误拒，第一组失败、第二组成功时绑定与访问日志指向实际服务者，成功请求只记一次；W5 流结束后无残留许可。故障路径产生的实际资源消耗另记，不把它误计为一次成功服务。

**B. 限时调度采样。** 保留[现有访问日志](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/reference/router-access-log-fields.md)，参考 [llm-d 的采集边界](https://github.com/llm-d/llm-d-router/blob/b77a96b6b85b0f0466d11be099ecd5ed0a1f215b/docs/scheduling_capture.md)补齐失败路径。建议记录如下字段，默认关闭，限制采样时长和字节数，不存 prompt、原始会话键或请求头。

```text
decision: request_id, profile_revision, stage, attempt, queue_wait_us
candidate: pod_uid, eligible, exclusion_reason, matched_blocks, total_blocks,
           active_prefill_tokens, active_decode_blocks, metric_age_ms, scores
outcome: selected_uid, served_uid, finish_reason, reported_cached_tokens,
         usage_source, usage_present, first_token_us
```

不可用的工作量数据记录为缺失，不填零。验收：对一条包含重试的请求可还原每次选点；无候选时也有原因；对比关闭和开启采样时的 CPU、内存与 TTFT。

**C. 可选的工作量评分与会话策略。** 先影子计算，不改变选点。W1 验证工作量评分，W2 单独验证会话策略，不在同一轮同时修改两者。只有有效吞吐提升跨轮次稳定，且新会话尾延迟、租户份额、错误率与资源预算均符合预设门槛时，才进入小流量发布。若简单策略达到相同目标，保留简单方案。
