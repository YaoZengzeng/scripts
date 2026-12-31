# Kthena KV Cache Aware 真机正确性测试

目标：在两张 RTX 4000 Ada 上，验证真实推理引擎的 KV 事件是否经过 Kthena Runtime、索引和 `kvcache-aware` 插件，最终把请求送到能复用前缀的后端。不是压测，不用 TTFT 快慢猜命中。

**默认 56 条**（2 引擎 × 2 索引模式 × 14 场景），加 `--reset` 为 **64 条**。峰值申请 **2 张 GPU**，单节点双卡或两个单卡节点均可。默认总预算 1,800 秒，包含启动和清理预留，超时未执行的用例不记成功。**尚未在云上 GPU 集群实测时长或验证镜像兼容性。**

## 执行

在能访问目标集群的 Linux/macOS 机器上安装 Python 3.10+ 和 `kubectl`，无需 pip、Helm、Kthena CRD、Volcano 或已有 Redis。使用支持 `nvidia.com/gpu` 的 IPv4 集群，至少有两张空闲卡。需要创建、读取、删除临时 Namespace，在其中创建 Pod、ConfigMap，读取 Pod、日志、事件并做 `pods/portforward` 的权限。测试 Pod 不挂载 API 凭据，需允许同命名空间 Pod IP 直连。

```bash
cd kthena-kv-cache-tests
python3 run.py --plan          # 离线查看矩阵，不访问集群
python3 -m unittest -v         # 离线验证断言和夹具

CTX="$(kubectl config current-context)"
python3 run.py --context "$CTX" --out results/first
```

每次使用新输出目录。首次联调可以先缩小范围，以下为独立运行示例，不必依次执行：

```bash
python3 run.py --context "$CTX" --engine vllm --mode memory
python3 run.py --context "$CTX" --engine sglang --mode redis --settle 5
python3 run.py --context "$CTX" --reset --budget 1800
```

`--reset` 只操作本次新建的 A 引擎，在所有普通场景结束后调用 vLLM `/reset_prefix_cache` 或 SGLang `/flush_cache`。vLLM 的该接口要求 `VLLM_SERVER_DEV_MODE=1`，所以默认关闭，仅在隔离测试环境使用。没有创建 Service、Ingress 或 LoadBalancer；本机转发仅监听 `127.0.0.1`。

### 半小时预算的前提

**建议提前在候选节点拉取镜像并准备模型。** 这部分若在运行时进行也会计入预算。默认 `Qwen/Qwen3-0.6B`、单卡单进程、上下文上限 4096、每次最多生成 8 token，关闭 CUDA Graph 以减少启动开销。未设置本地路径时，各引擎容器会单独下载模型。单轮等待两台引擎就绪最多 720 秒，受总预算限制；建议把每轮镜像和引擎启动控制在 8 分钟内。

| 环境变量 | 默认值 / 用途 |
|---|---|
| `ROUTER_IMAGE` | `ghcr.io/volcano-sh/kthena-router:latest` |
| `RUNTIME_IMAGE` | `ghcr.io/volcano-sh/runtime:latest` |
| `VLLM_IMAGE` | `vllm/vllm-openai:v0.13.0` |
| `SGLANG_IMAGE` | `lmsysorg/sglang:v0.5.19` |
| `REDIS_IMAGE` | `redis:7.4-alpine`，只在包含 Redis 的轮次创建 |
| `MODEL` | `Qwen/Qwen3-0.6B`，同时作为 served model、Runtime 和 Router 模型标识 |
| `MODEL_HOST_DIR` | 可选，所有候选 GPU 节点上已下载完整模型的相同绝对目录，按只读 hostPath 挂载到 `/weights`，不是 HF 缓存根目录 |
| `HF_ENDPOINT` | 默认 `https://huggingface.co`；可切换至可访问的模型源 |
| `NODE_SELECTOR` | 可选，只作用于两个 GPU Pod，JSON 字符串，如 `'{"pool":"ada"}'`，按实际节点标签填写 |

建议将 `ROUTER_IMAGE` 与 `RUNTIME_IMAGE` 一起固定到待测提交构建的镜像或 digest。脚本按 [Kthena 3dd7e25d](https://github.com/volcano-sh/kthena/tree/3dd7e25ddd558da853ac47e68a28cb078bfa288b) 的[插件配置与日志](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/pkg/kthena-router/scheduler/plugins/kvcache_aware.go)编写，`latest` 不保证与该提交一致。更换模型时需确认支持 Chat、Completions、引擎分词和前缀缓存，且短输入及长前缀仍满足测试阈值。

## 测试拓扑与判据

1. vLLM 和 SGLang **串行**，每轮新建一个 `kvcheck-<随机值>` 命名空间；上一轮命名空间删除成功才进入下一轮。A、B 各申请一张 GPU，彼此独立，不做张量并行。
2. 两种模式一起跑时，每个引擎通过 ZMQ `5557` 发布一次事件，两只 Runtime 分别订阅。memory Runtime 在 `8900` 提供事件流；Redis Runtime 在 `8901` 运行，向独立 Redis 写入索引。两条链路不共享索引，但共享引擎的物理缓存，所以每种模式使用独立随机前缀。指定单模式时只部署对应 Runtime。
3. 每种模式有四个 CPU Router，分别使用主配置、截断和回退、块大小错配、禁止回退配置。用 [file source](https://github.com/volcano-sh/kthena/blob/3dd7e25ddd558da853ac47e68a28cb078bfa288b/docs/kthena/docs/user-guide/standalone-router.md) 加载真实 ModelServer、ModelRoute 和 Pod IP。`pool:a`、`pool:b` 是 Router 的静态端点名，Runtime `--pod` 对应 `pool:a.<namespace>`、`pool:b.<namespace>`，不能简单替换为 Pod 名。
4. 先启动主 Router，确认 memory 与两只 Runtime 建流。通过 `kubectl port-forward` **直连引擎**预热指定内容，不经过 Router，不手工写索引。随后启动其余 Router，检查迟加入的实例能否读取既有状态。`--settle` 默认 3 秒，用于预热后、冷请求复用前和清缓存后的事件传播。
5. 每个 Router 串行发请求，要求评分日志只出现预期次数，且候选同时包含 A/B。按 `X-Request-ID` 查 JSON 访问日志的 `selected_pod`，再核对 OpenAI 响应的 `usage.prompt_tokens_details.cached_tokens`。仅轮询日志，**不重发被测请求**，否则第一次误路由可能把错误实例也预热。流式请求必须收到 usage 和 `[DONE]`。

### 每种引擎和模式都执行的场景

| 场景 | 操作与期望 |
|---|---|
| `cold` | 未预热前缀；查索引成功、无归属，记录实际选点 |
| `short` | `Hi` 不满 16 token，不能命中整块 |
| `second-turn` | 重放 `cold` 的输入，必须命中第一次实际选中的实例，验证实时事件闭环 |
| `repeat-a` / `repeat-b` | 独立预热 A、B 后分别重放，另一端不得分，避免总选同一端也通过 |
| `partial` | 在 A 已热输入后追加新尾部；仍选 A，但不能给满分 |
| `suffix-only` | 改变开头、保留大量相同后缀，不得按散块命中 |
| `longest` | A、B 有公共前缀，只有 B 有更长连续匹配；要求 `B > A > 0` 且选 B |
| `chat` / `stream` | Chat 模板和 SSE 返回，分别在 A、B 验证真实复用 |
| `both` | 两端都有同一前缀，得分相等且至少 90，任一端均可，但必须实际复用 |
| `late` | 迟加入的 Router 在专用分词服务不可达时回退到引擎；只查前 4 块，B 得 100 分。Redis 使用默认 `indexMode` |
| `wrong-block` | 引擎块大小 16，Router 按 32 分块；即使两端实际复用，插件也不应识别为匹配 |
| `no-fallback` | 分词服务不可达且禁止回退；KV 评分跳过，其他策略仍应完成推理 |
| `cleared` / `retained`（可选） | 清掉 A 后，其旧前缀无归属；B 的独立热前缀仍选 B，且 A 不得分 |

主配置用 `least-request` 权重 1、`kvcache-aware` 权重 10，减少其他因素干扰。预期单端命中时，要求正确端严格胜出、KV 得分至少 70、实报复用至少 65%；双端热场景要求实际复用至少 85%。这些是该合成负载的验收下限，不代表线上命中率。**热请求缺失缓存用量直接失败**；零命中时有些引擎省略该字段，允许缺失，但必须有查索引成功且无得分的证据。分词报错、查库失败不能当成冷请求通过。

## 结果与定位

`summary.json` 汇总 `passed`、`failed`、`not_run`、`errors` 和总秒数。只有全部计划执行并通过且清理无错误才返回 0。各引擎子目录保存 `results.jsonl`、`warmup.jsonl`、部署清单、Router 和 Runtime 日志、Pod 状态与事件（诊断采集受时间预算限制）。

| 现象 | 先检查 |
|---|---|
| `not_run` 或引擎未 Ready | `events.json`、`pods.json` 和 `a-engine.log`：GPU 调度、驱动、镜像、权重和启动参数 |
| 热请求 `scores={}`，引擎有缓存 | ZMQ topic、Runtime 是否收到事件、模型名、块大小、owner 标识和分词一致性 |
| 只有 memory 失败 | `*-memory.log` 的注册、流中断、迟加入快照；核实 Runtime 端口为 8900 |
| 只有 Redis 失败 | `*-redis-runtime.log`、`index-index.log`、Router 的 Redis 查询错误或熔断 |
| 选点正确但 `cached` 缺失 | 核对 `--enable-prompt-tokens-details`、`--enable-cache-report` 和流式 usage；不应仅凭选点判通过 |
| 缺少 scoring 或 access log | 核对待测镜像、`--v=4`、JSON 日志格式和 `X-Request-ID`，查看对应 Router 原始日志 |

普通退出、异常或中断时会采集诊断并尝试删除本轮命名空间；Pod 另设 `activeDeadlineSeconds`。如果本机被强制终止、集群断连或命名空间删除超时，核对输出中的精确命名空间名后手工清理。时间预算是运行器的截止控制，不保证集群端资源严格在 30 分钟内完成回收。

**范围限制：** 这套测试关注单模型聚合式推理的数据面，不验证 informer 下的 Pod UID 变化、生产流量并发、PD 分离、多模态、TensorRT-LLM、长时间淘汰或真实专用 Tokenizer 服务的成功路径。`--reset` 验证清空事件，不等同于显存压力下的逐块淘汰。
