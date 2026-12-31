# AI Maintainer · Kthena

面向 `volcano-sh/kthena` 的 Copilot CLI 插件。它按需执行评审，不监听仓库事件，也不在后台定时消耗 Credits。只支持该仓库，数字参数一律解释为 Kthena PR 编号。

## 安装与调用

需要 Python 3.10+、Git、已登录 GitHub.com 的 `gh` 和支持插件的 Copilot CLI。使用有对应权限的 GitHub 账号。换机器时重新安装即可，不依赖历史会话。

```bash
copilot plugin install YaoZengzeng/scripts:ai-maintainer
copilot plugin list
copilot skill list
```

在终端安装后新开 `copilot`，用 `/skills list`、`/agent` 查看入口。以下是**会话内**命令（把 2463 换成目标编号）：

```text
/ai-maintainer:review-pr 2463 --dry-run
/ai-maintainer:review-pr https://github.com/volcano-sh/kthena/pull/2463
/ai-maintainer:refresh-knowledge /path/to/kthena
```

- `--dry-run` 只在本地展示候选问题。已关闭或已合入的 PR 也只读。
- **不加 `--dry-run` 时，开放的 PR 有有效问题就会发表英文行内 COMMENT**。没有问题不发言；不批准、不合并、不代写评论回复。默认先检查改动是否必要，再读调用链和已有讨论，避免重复。脚本只能拦截文本重复，语义去重由评审者负责。
- 日常评审不必手动选 Agent。只有跨组件结论存在争议时，才考虑让 `ai-maintainer:counterexample` 针对一个结论反证。它只有读和搜索工具，需要提供对应版本的代码或摘录。
- 当前 CLI 支持直接安装子目录，但已标记该安装方式为弃用。也可在克隆的 scripts 仓库根目录用 `copilot --plugin-dir ./ai-maintainer` 临时加载源码；避免同时加载两份。

## 评审流程与开销

`skills/review-pr/review.py` 通过 `gh` 分页收集 PR、改动文件、行内讨论和普通评论，固定 base、merge base 和 head。按新旧文件路径推荐 `knowledge/` 下的短卡片，不自动把整库、历史样本或所有 Agent 加入上下文。路径只是提示，不能替代阅读当前源码。

仅采集数据或检查主线变化时，不需要调用模型。在本目录运行：

```bash
OUT=$(mktemp -d)
python3 skills/review-pr/review.py collect 2463 "$OUT"
python3 skills/review-pr/review.py drift /path/to/kthena origin/main
```

`collect` 会在空目录生成 `pr.json`、`discussion.json` 和各个 `file-N.json`。只需预览时不要使用 `--post`。发布只接受新增行，前置检查会重新对比 PR 和讨论快照；检查与提交并非 GitHub 原子操作。不要将快照、评测结果或日志提交到仓库。

简单 PR 有额外指令成本；复杂 PR 可能因减少重复检索而节省，也可能因反证增加开销。用同一模型、相同 SHA、独立新会话和相同只读要求，分别比较不加载插件与使用插件时的 `/usage` 当前会话用量、耗时、有效问题和误报。不要用账号总余额的差额估算单次成本。`/limits set max-ai-credits 50000` 是当前会话的软上限，不是预付额度或插件默认配置；单次响应可能越过上限。

## 更新知识库

建议每月一次，或在调度框架、缓存协议、API/Helm 默认值、控制器生命周期、贡献规范变更后检查。无需每个 PR 重建。基线见 [baseline](skills/review-pr/knowledge/baseline)。

1. 准备完整 Kthena 克隆，确认上游 remote 指向 `volcano-sh/kthena`。`refresh-knowledge` 默认只检查，不改工作区。离线 `drift` 只读本地 Git 对象，需自行先更新引用。输出 `unmapped` 表示需人工分类，不代表没有影响。
2. 需要更新时，在可写的 scripts 源码工作区启动会话，运行 `/ai-maintainer:refresh-knowledge /path/to/kthena --update /path/to/scripts/ai-maintainer`。核对变动后再更新卡片、路径匹配和基线，不直接改插件安装副本。
3. 审阅差异、回放案例，发布时同步提高 `plugin.json` 版本。推送源码后在使用端执行 `copilot plugin update ai-maintainer` 并新开会话。更新安装副本不等于自动重写知识库。

## 历史评审分析

[2026-12-31 历史评审分析](evaluation/review-history.md) 包含统计口径、原始讨论、合入实现和反例。日常 Review 只按路径选择知识卡片，不加载报告、原始讨论全集或评测答案。

```bash
OUT=$(mktemp -d)
python3 evaluation/history.py "$OUT" --collect --clone /path/to/kthena --remote
```

使用 GitHub.com 的 `gh` 身份读取公开的 Kthena 评审。`--collect` 分页收集并跳过已有 PR 文件，适合中断续跑；重做完整快照必须换空目录。`--clone` 对比本地完整克隆的 `origin/main`（可用 `--ref` 指定提交）。`--remote` 还会查询本地不可直接比较的 GitHub 文件对象。省略 `--collect` 和 `--remote` 可离线重算。评审正文、原始评论及部分回复只保留在临时目录，不提交。GitHub 搜索超过 1000 个结果或某 PR 同一作者超过 100 次评审时会停止，避免静默截断。

## 历史回放

在本目录运行，使用包含上游合并历史的完整克隆：

```bash
python3 -B -m unittest discover -s tests
OUT=$(mktemp -d)
python3 evaluation/replay.py generate /path/to/kthena "$OUT"
```

11 个真实修复各生成正向修复和反向回退两份 diff，覆盖扩缩容、事件处理、控制器、Helm、队列和重试。每次只向评审者提供 `inputs/` 中的一份 diff，不展示答案、不访问线上讨论、不发布评论。混排不是严格盲测：知识卡片包含部分相关历史，正式比较应另留未收录样本。

完成后由人工对照 `answers.json` 的目标行为填写 `judgments.json`，格式为每个样本文件名对应一个布尔值，例如 `{"00.diff":true,"01.diff":false}`（实际需覆盖全部样本）。`true` 表示评审者声称变更引入了该目标问题，不是表示回答正确。

```bash
python3 evaluation/replay.py score "$OUT/answers.json" "$OUT/judgments.json"
```

输出仅衡量这些指定问题的命中、误报、漏报、精确率和召回率，不代表真实 PR 总体质量，也不自动调用付费模型。
