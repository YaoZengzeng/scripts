# 实验记录与复现

[返回总览](README.md) · [行为分析](findings.md) · [性能分析](performance.md)

基线 `3dd7e25ddd558da853ac47e68a28cb078bfa288b`。Linux/amd64，Go 1.27.0，AMD EPYC 9474F，`GOMAXPROCS=4`。这些是本地进程内的行为探针和函数微基准，未使用 GPU、在线集群或真实 Redis。没有测端到端吞吐、缓存命中率或线上延迟分位数。

## 行为记录

每组条件重复三次，结果一致。探针有意断言**当前观察到的现象**，不是修复后的目标；修复后应重写断言，而非让主线保持这些行为。

| 用例 | 关键输出 | 控制变量 |
|---|---|---|
| `TestArchLimit` | `limit=429 remove=429 recreate=404` | 每个步骤等 ModelRoute 回调完成；没有注册目标后端，404 表示越过限流 |
| 同一用例的乱序段 | `latest applied=404 delayed older applied=429` | 仅延后较早事件的回调，两个限流配置均非空 |
| `TestArchPair` | `rank 6: no valid prefill-decode pod pairs found`；`rank 1: default/decode5` | 仅改变唯一可配对 Decode 的得分；固定评分，不依赖 map 遍历顺序 |
| `TestArchPD` | `attempts=2 binding=ms/p1->d1 tokens=0 requests=0` | 第一组失败且未写响应，第二组返回 10 个输出 token；手工复现绑定再代理的调用顺序，未加载真实插件链 |
| `TestArchCompletion` | `status=404 marks=1` | 仅记录完成方法被调用的次数，不把它等同于下一次实际命中 |
| `TestArchQueue` | `route=false queue=true stats=[]` | 在存在性读取与入队之间删除最后一条路由；用串行调用固定交错，不估算其发生概率 |

## 原始微基准

各列为一轮 Go Benchmark 的 `ns/op`，不是单个请求的采样。每轮 `-benchtime=250ms`；报告采用三轮中位数。不同机器、调度负载、内存布局和键分布会影响结果。

| 基准 | 第 1 轮 | 第 2 轮 | 第 3 轮 | B/op | allocs/op |
|---|---:|---:|---:|---:|---:|
| Top-5 / 8 Pods | 3105 | 2830 | 2972 | 264 | 5 |
| Top-5 / 128 Pods | 43886 | 40130 | 45421 | 2440 | 5 |
| Wake / 1 空队列 | 32.28 | 34.64 | 33.14 | 0 | 0 |
| Wake / 100 空队列 | 2645 | 2313 | 2344 | 0 | 0 |
| Wake / 1000 空队列 | 30911 | 27265 | 29502 | 0 | 0 |
| Sweep / 1 万块 | 1610233 | 1558861 | 1645697 | 0 | 0 |
| Sweep / 10 万块 | 44403538 | 36330188 | 44241534 | 0 | 0 |

`Wake` 仅测试空堆扫描，不含队列创建、调度、并发争用或实际唤醒。`Sweep` 只测试所有块仍有效的完整遍历，不含初始化、并发读写或淘汰。`TopN` 使用仓库自带的 `BenchmarkTopNPodInfos`。

## 如何复现

使用完整 Kthena 克隆，在独立的干净工作树检出上述提交。将下方四段 Go 代码分别保存到标题所示路径，保留仓库已有的测试辅助类型。使用默认环境，不设置额外的调度、会话或 Redis 变量。在该工作树根目录用 Bash 运行：

```bash
export GOMAXPROCS=4
go test ./pkg/kthena-router/{router,scheduler,datastore} \
  -run '^TestArch' -count=3 -timeout=60s -v
go test ./pkg/kthena-router/scheduler -run '^$' \
  -bench '^BenchmarkTopNPodInfos$/^pods=(8|128)$/^topN=5$' \
  -benchmem -benchtime=250ms -count=3
go test ./pkg/kthena-router/{datastore,scheduler/plugins} -run '^$' \
  -bench '^BenchmarkArch' -benchmem -benchtime=250ms -count=3
```

另选取主线已有的 Profile 切换、GC、队列取消及优雅退出测试作为对照。这些用例通过不意味着上述未覆盖路径也正确。

```bash
go test ./pkg/kthena-router/{scheduler,scheduler/plugins,datastore} ./cmd/kthena-router/app \
  -run '^(TestPluginChainManager_(StaleFailureDiscarded|ReferenceSwitchLifecycle)|TestKVBlockMemoryIndex_GC.*|TestSessionBoost_AdmissionBeforeAbandonReleases|TestSessionBoostQueue_BackpressureDrainsCancelledWhenBusy|TestServerShutdownOrder|TestServerRunDrainsInFlightRequestsOnShutdown)$' \
  -count=1 -timeout=120s
```

## 探针源码

### `pkg/kthena-router/datastore/arch_probe_test.go`

```go
package datastore

import (
	"fmt"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	meta "k8s.io/apimachinery/pkg/apis/meta/v1"

	api "github.com/volcano-sh/kthena/pkg/apis/networking/v1alpha1"
)

func BenchmarkArchWake(b *testing.B) {
	for _, n := range []int{1, 100, 1000} {
		b.Run(fmt.Sprint(n), func(b *testing.B) {
			s := New().(*store)
			s.fairnessQueueConfig.SessionBoostEnabled = true
			for i := 0; i < n; i++ {
				s.requestWaitingQueue.Store(fmt.Sprint(i), &RequestPriorityQueue{sessionBoost: true})
			}
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				s.recheckSessionBoostQueues()
			}
		})
	}
}

func TestArchQueue(t *testing.T) {
	s := New().(*store)
	s.Run(t.Context())
	route := &api.ModelRoute{ObjectMeta: meta.ObjectMeta{Namespace: "default", Name: "mr"}, Spec: api.ModelRouteSpec{ModelName: "demo"}}
	require.NoError(t, s.AddOrUpdateModelRoute(route))
	require.True(t, s.HasModel("demo"))
	require.NoError(t, s.DeleteModelRoute("default/mr"))
	req := &Request{ModelName: "demo", RequestTime: time.Now(), NotifyChan: make(chan struct{}), CancelCh: t.Context().Done()}
	require.NoError(t, s.Enqueue(req))
	select {
	case <-req.NotifyChan:
	case <-time.After(3 * time.Second):
		t.Fatal("not dequeued")
	}
	if req.Release != nil {
		req.Release()
	}
	_, ok := s.requestWaitingQueue.Load("demo")
	t.Logf("route=%v queue=%v stats=%v", s.HasModel("demo"), ok, s.GetRequestWaitingQueueStats())
	require.True(t, ok)
	require.False(t, s.HasModel("demo"))
}
```

### `pkg/kthena-router/router/arch_probe_test.go`

```go
package router

import (
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/stretchr/testify/require"
	core "k8s.io/api/core/v1"
	meta "k8s.io/apimachinery/pkg/apis/meta/v1"

	api "github.com/volcano-sh/kthena/pkg/apis/networking/v1alpha1"
	"github.com/volcano-sh/kthena/pkg/kthena-router/common"
	"github.com/volcano-sh/kthena/pkg/kthena-router/connectors"
	"github.com/volcano-sh/kthena/pkg/kthena-router/datastore"
	"github.com/volcano-sh/kthena/pkg/kthena-router/scheduler/framework"
	"github.com/volcano-sh/kthena/pkg/kthena-router/sessionsticky"
)

type barrierStore struct {
	datastore.Store
	done  chan struct{}
	marks int
	gate  chan struct{}
}

func (s *barrierStore) RegisterCallback(k string, f datastore.CallbackFunc) func() {
	if k != "ModelRoute" {
		return s.Store.RegisterCallback(k, f)
	}
	return s.Store.RegisterCallback(k, func(e datastore.EventData) {
		if e.ModelRoute != nil && e.ModelRoute.ResourceVersion == "hold" {
			<-s.gate
		}
		f(e)
		s.done <- struct{}{}
	})
}
func (s *barrierStore) MarkSessionRequestCompleted(model, id string) {
	s.marks++
	s.Store.MarkSessionRequestCompleted(model, id)
}
func TestArchLimit(t *testing.T) {
	s := &barrierStore{Store: datastore.New(), done: make(chan struct{}, 10)}
	r := NewRouter(s, "../scheduler/testdata/configmap.yaml", common.NewTransportRegistry())
	n := uint32(1)
	route := &api.ModelRoute{ObjectMeta: meta.ObjectMeta{Namespace: "default", Name: "mr"}, Spec: api.ModelRouteSpec{ModelName: "demo", RateLimit: &api.RateLimit{Unit: api.Hour, InputTokensPerUnit: &n}, Rules: []*api.Rule{{TargetModels: []*api.TargetModel{{ModelServerName: "ms"}}}}}}
	request := func() int {
		w := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(w)
		c.Request = httptest.NewRequest("POST", "/v1/chat/completions", strings.NewReader(`{"model":"demo","messages":[{"role":"user","content":"a sufficiently long prompt"}]}`))
		c.Request.Header.Set("Content-Type", "application/json")
		r.HandlerFunc()(c)
		return w.Code
	}
	require.NoError(t, s.AddOrUpdateModelRoute(route))
	<-s.done
	before := request()
	update := route.DeepCopy()
	update.Spec.RateLimit = nil
	require.NoError(t, s.AddOrUpdateModelRoute(update))
	<-s.done
	after := request()
	require.NoError(t, s.DeleteModelRoute("default/mr"))
	<-s.done
	require.NoError(t, s.AddOrUpdateModelRoute(update))
	<-s.done
	fresh := request()
	t.Logf("limit=%d remove=%d recreate=%d", before, after, fresh)
	require.Equal(t, 429, before)
	require.Equal(t, 429, after)
	require.NotEqual(t, 429, fresh)
	s.gate = make(chan struct{})
	older := route.DeepCopy()
	older.ResourceVersion = "hold"
	require.NoError(t, s.AddOrUpdateModelRoute(older))
	newer := route.DeepCopy()
	newer.ResourceVersion = "later"
	limit := uint32(1000)
	newer.Spec.RateLimit.InputTokensPerUnit = &limit
	require.NoError(t, s.AddOrUpdateModelRoute(newer))
	<-s.done
	first := request()
	close(s.gate)
	<-s.done
	second := request()
	t.Logf("latest applied=%d delayed older applied=%d", first, second)
	require.NotEqual(t, 429, first)
	require.Equal(t, 429, second)
}

func TestArchPD(t *testing.T) {
	s := datastore.New()
	r := NewRouter(s, "../scheduler/testdata/configmap.yaml", common.NewTransportRegistry())
	r.sessionStickyStore = sessionsticky.NewMemoryStore()
	defer r.sessionStickyStore.Close()
	c, _ := gin.CreateTestContext(httptest.NewRecorder())
	c.Request = httptest.NewRequest("POST", "/v1/chat/completions", nil)
	c.Set(common.UserIdKey, "user")
	pod := func(name string) *datastore.PodInfo {
		return datastore.NewPodInfo(&core.Pod{ObjectMeta: meta.ObjectMeta{Name: name}}, "")
	}
	ctx := &framework.Context{Model: "demo", PDGroup: &api.PDGroup{}, PrefillPods: []*datastore.PodInfo{pod("p1"), pod("p2")}, DecodePods: []*datastore.PodInfo{pod("d1"), pod("d2")}}
	r.finalizeSessionSticky(c, ctx, &api.SessionSticky{}, "session", "key", sessionsticky.Binding{}, false, "ms")
	m := &mockKVConnector{}
	m.proxyHandler = func(c *gin.Context, _ map[string]interface{}, _, _ string, _ *connectors.OnFlightHooks) (int, error) {
		if m.calls.Load() == 1 {
			return 0, fmt.Errorf("unavailable")
		}
		c.String(200, "ok")
		return 10, nil
	}
	require.NoError(t, r.proxyToPDDisaggregated(c, c.Request, ctx, m, nil, 8000, 0))
	got, ok := r.sessionStickyStore.Get(t.Context(), "key")
	require.True(t, ok)
	tokens, err := s.GetTokenCount("user", "demo")
	require.NoError(t, err)
	requests, err := s.GetRequestCount("user", "demo")
	require.NoError(t, err)
	t.Logf("attempts=%d binding=%s tokens=%v requests=%v", m.calls.Load(), got.String(), tokens, requests)
	require.Equal(t, int32(2), m.calls.Load())
	require.Equal(t, "d1", got.Pod)
	require.Zero(t, tokens)
	require.Zero(t, requests)
}

func TestArchCompletion(t *testing.T) {
	old := EnableSessionBoost
	EnableSessionBoost = true
	defer func() { EnableSessionBoost = old }()
	t.Setenv("ENABLE_SESSION_BOOST", "true")
	s := &barrierStore{Store: datastore.New(), done: make(chan struct{}, 10)}
	r := NewRouter(s, "../scheduler/testdata/configmap.yaml", common.NewTransportRegistry())
	s.Run(t.Context())
	route := &api.ModelRoute{ObjectMeta: meta.ObjectMeta{Namespace: "default", Name: "mr"}, Spec: api.ModelRouteSpec{ModelName: "demo", Rules: []*api.Rule{{TargetModels: []*api.TargetModel{{ExternalModelProviderName: "missing"}}}}}}
	require.NoError(t, s.AddOrUpdateModelRoute(route))
	<-s.done
	w := httptest.NewRecorder()
	c, _ := gin.CreateTestContext(w)
	c.Request = httptest.NewRequest("POST", "/v1/chat/completions", strings.NewReader(`{"model":"demo","messages":[{"role":"user","content":"hello"}]}`))
	c.Request.Header.Set("Content-Type", "application/json")
	c.Request.Header.Set(s.GetSessionIDHeader(), "session")
	r.sessionBoostTimeout = time.Second
	r.HandlerFunc()(c)
	t.Logf("status=%d marks=%d", w.Code, s.marks)
	require.Equal(t, 404, w.Code)
	require.Equal(t, 1, s.marks)
}
```

### `pkg/kthena-router/scheduler/arch_probe_test.go`

```go
package scheduler

import (
	"fmt"
	"testing"

	"github.com/stretchr/testify/require"
	core "k8s.io/api/core/v1"
	meta "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/types"

	api "github.com/volcano-sh/kthena/pkg/apis/networking/v1alpha1"
	"github.com/volcano-sh/kthena/pkg/kthena-router/common"
	"github.com/volcano-sh/kthena/pkg/kthena-router/datastore"
	"github.com/volcano-sh/kthena/pkg/kthena-router/scheduler/framework"
)

func TestArchPair(t *testing.T) {
	s := datastore.New()
	k := types.NamespacedName{Namespace: "default", Name: "ms"}
	pd := &api.PDGroup{GroupKey: "group", DecodeLabels: map[string]string{"role": "decode"}, PrefillLabels: map[string]string{"role": "prefill"}}
	ms := &api.ModelServer{ObjectMeta: meta.ObjectMeta{Name: k.Name, Namespace: k.Namespace}, Spec: api.ModelServerSpec{WorkloadSelector: &api.WorkloadSelector{PDGroup: pd}}}
	require.NoError(t, s.AddOrUpdateModelServer(ms, nil))
	add := func(role string, i int) {
		pod := &core.Pod{ObjectMeta: meta.ObjectMeta{Namespace: k.Namespace, Name: fmt.Sprint(role, i), Labels: map[string]string{"role": role, "group": fmt.Sprint(i)}}, Status: core.PodStatus{PodIP: fmt.Sprintf("10.0.0.%d", i+1)}}
		require.NoError(t, s.AddOrUpdatePod(pod, []*api.ModelServer{ms}))
	}
	for i := 0; i < 6; i++ {
		add("decode", i)
	}
	add("prefill", 5)
	pods, err := s.GetDecodePods(k)
	require.NoError(t, err)
	require.Len(t, pods, 6)
	scores := map[*datastore.PodInfo]int{}
	var last *datastore.PodInfo
	for _, p := range pods {
		scores[p] = 10
		if p.GetPodNamespacedName().Name == "decode5" {
			last = p
			scores[p] = 1
		}
	}
	ctx := &framework.Context{ModelServerName: k, PDGroup: pd, Prompt: &common.ChatMessage{}, ScheduleChain: &PluginChain{scores: []framework.WeightedScorePlugin{{Plugin: &partialScorer{scores: scores}, Weight: 1}}}}
	sched := NewScheduler(s)
	err = sched.Schedule(ctx, pods)
	t.Logf("rank 6: %v", err)
	require.ErrorContains(t, err, "no valid prefill-decode")
	scores[last] = 20
	require.NoError(t, sched.Schedule(ctx, pods))
	t.Logf("rank 1: %s", ctx.DecodePods[0].GetPodNamespacedName())
}
```

### `pkg/kthena-router/scheduler/plugins/arch_probe_test.go`

```go
package plugins

import (
	"fmt"
	"testing"
	"time"
)

func BenchmarkArchSweep(b *testing.B) {
	for _, n := range []int{10000, 100000} {
		b.Run(fmt.Sprint(n), func(b *testing.B) {
			idx := NewKVBlockMemoryIndex(0)
			blocks := make([]uint64, n)
			for i := range blocks {
				blocks[i] = uint64(i + 1)
			}
			err := idx.Apply("pod.ns", &KVEventPayload{ModelName: "m", Events: []KVEvent{{Type: kvEventStored, BlockHashes: blocks, Timestamp: time.Now().Unix()}}})
			if err != nil || len(idx.blocks["m"]) != n {
				b.Fatal(err)
			}
			live := map[string]int64{"pod.ns": 1}
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				idx.gcStaleEntries(live)
			}
			b.StopTimer()
			if len(idx.blocks["m"]) != n {
				b.Fatal("unexpected eviction")
			}
		})
	}
}
```
