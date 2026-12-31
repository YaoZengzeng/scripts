# Kthena 历史评审分析 · 2026-12-31

本轮提炼的是**如何判断一个问题值得评论**，不是模仿过往措辞。早期的表扬、格式偏好、已存在问题以及被后续讨论纠正的观点，都不作为自动发评依据。以下统计覆盖整个检索集；逐项核对代码和讨论的是精选案例，并非给每条意见贴了正确性标签。

## 样本与边界

GitHub.com 检索 `repo:volcano-sh/kthena is:pr reviewed-by:YaoZengzeng` 得到 312 个 PR。排除本人提交的 66 个后，246 个 PR 中 159 个已合并、36 个关闭未合并、51 个仍开放。统计截至采集时刻，不是单独的 2026 年年度数据。

| 口径 | 结果 |
|---|---:|
| 正式 Review 记录（同一 PR 可有多次） | 561 |
| 至少有一条本人发起的行内讨论的 PR | 232 |
| 本人发起的行内讨论（不含跟帖） | 644 |
| 按首次评论时间分年 | 2025 年 42，2026 年 602 |
| 有回复 / 已解决 / 已过时（可重叠） | 356 / 178 / 369 |
| 同一 PR 在至少两个不同原始提交上发起过讨论 | 50 |

按评论锚点路径：`pkg/kthena-router/` 256，`docs/` 141，`test/e2e/` 93，`pkg/model-serving-controller/` 25，`python/` 11，`charts/` 10，`pkg/autoscaler/` 5，其余 103。路径不是问题类别。例如在 Go 实现上指出文档不符，仍算 Go 路径。文档与 E2E 合计 234 条，因此为两者单设按需卡片。

对已合并 PR 的 396 条首评，使用 [主线快照](https://github.com/volcano-sh/kthena/commit/3dd7e25ddd558da853ac47e68a28cb078bfa288b) 的第一父链识别 GitHub merge commit，比较评论原始提交与合并第二父提交的同路径文件；本地无法沿祖先关系比较时，再读取 GitHub 对象 ID。320 条对应路径发生变化，42 条未变，34 条缺少可比对象或标准合并记录。**不能据此计算采纳率**：同一文件可能因其他理由修改，也可能在不同文件解决；同路径的多条评论分别计数。采集时只保留每个本人发起线程的前五条评论，回复数量以 GitHub 的总数判断。

## 六个从行评到实现的闭环

下表链接到讨论和可独立回放的提交。提交证实了最终行为，不代表评审是改动的唯一原因。回放仅选相关生产路径，正向为修复、反向为人工构造的回退。

| 评审 | 能区分正确与错误实现的输入 | 合入前实际改动 |
|---|---|---|
| [状态判断](https://github.com/volcano-sh/kthena/pull/1626#discussion_r3860180365) | 模板不变，只增加副本 | [区分普通扩缩容进度与版本滚动](https://github.com/volcano-sh/kthena/commit/0be9634a) |
| [请求归因](https://github.com/volcano-sh/kthena/pull/1642#discussion_r3803802563) | 不存在的模型，分别开关队列；两端都可能返回 404 | [统一为 route_not_found，不把路由失败记成调度失败](https://github.com/volcano-sh/kthena/commit/aa90ed1d) |
| [队列唤醒](https://github.com/volcano-sh/kthena/pull/1853#discussion_r4281073367) | 一个 Pod 恢复容量，另一个抓取迟迟不结束 | [按单个 Pod 的刷新结果重新检查队列](https://github.com/volcano-sh/kthena/commit/4e2fc660) |
| [默认行为](https://github.com/volcano-sh/kthena/pull/2062#discussion_r4637578352) | 完全省略 behavior，观察算法开关 | [默认保持零值，不意外开启 panic mode](https://github.com/volcano-sh/kthena/commit/d5e96980) |
| [过期计数](https://github.com/volcano-sh/kthena/pull/2381#discussion_r4907642707) | 远端消失后空闲超过 TTL，再看第一次调度 | [本地副本不依赖下一次读取才过期](https://github.com/volcano-sh/kthena/commit/bd72d3db) |
| [跨重试串值](https://github.com/volcano-sh/kthena/pull/2444#discussion_r4941608393) | A 返回 503，B 连接失败且没有 HTTP 响应 | [切换尝试时一起更新 Pod、序号并清空旧状态](https://github.com/volcano-sh/kthena/commit/d0aac48d) |

## 什么时候应该撤销候选意见

1. **假定的不变量没有依据。** [副本序号讨论](https://github.com/volcano-sh/kthena/pull/1525#discussion_r3764436829)中，作者明确不同意“序号必须连续”的前提。[合入代码](https://github.com/volcano-sh/kthena/blob/7703c590/pkg/model-serving-controller/controller/model_serving_controller.go#L703)仍按数量计算缺口。除非找到依赖连续性的消费者，不能把这个假设当缺陷。
2. **修复已经移到入口。** [连接池讨论](https://github.com/volcano-sh/kthena/pull/1759#discussion_r4003803396)指出配对请求可能相互等待。[最终校验](https://github.com/volcano-sh/kthena/blob/4d1389ab/pkg/kthena-router/webhook/validator.go#L354-L364)在入口排除不支持的组合。复审时要先查实际配置通路，而非在连接器上机械重复同一评论。
3. **以为是回归，其实是刻意设定的边界。** [队列阈值讨论](https://github.com/volcano-sh/kthena/pull/2037#discussion_r4581311419)将比较符与重建成本、文档约定一起检查。先列出低于、等于、高于阈值的行为，再判断修改是否必要。
4. **测试只验证了伴随条件。** [全局限流](https://github.com/volcano-sh/kthena/pull/660#discussion_r2731595186)不能靠多副本部署证明，[最终测试](https://github.com/volcano-sh/kthena/blob/d13adab7/test/e2e/router/shared.go#L1064-L1090)分别访问多个 Pod。相反，[重复注册表测试](https://github.com/volcano-sh/kthena/pull/2078#discussion_r4661115038)已有上层消费者覆盖，不能把新增用例数量当价值。

## 复审顺序

先还原旧场景，检查新提交是否在上游校验、下游兜底或其他组件解决；再找最小反例和可观测后果。旧线程未解决不表示需要重复评论。已解决也不表示新代码必然正确。只有独立的新问题才另开行评。
