# Router: follow one request and one owner

Start at `cmd/kthena-router/app`, then `pkg/kthena-router/{router,datastore,scheduler}`. Check whether the path actually runs in the default listener, Gateway API, or standalone file mode. Compare single-stage vs prefill/decode routing only when both reach the edit.

- `scheduler/plugin_chain_manager.go`: identify the ModelServer, effective SchedulerProfile and pod set, then follow a profile replacement during an in-flight request. Verify who owns the old chain's cancellation. A missing profile and a temporarily stale informer are not equivalent.
- `datastore/session_boost_queue.go` shares heap and cancellation machinery with `fairness_queue.go`, not the ordering policy. Trace enqueue → capacity change → dequeue/cancel → release. Distinguish completed sessions from arrivals. Test zero backends and cancellation just after selection before claiming leaked capacity.
- `datastore/on_flight_counter.go`: each router publishes its own expiring counts. Separate a local exact count from a sampled remote estimate. Check retry, client cancellation and shutdown for balanced release; remote lag alone is not a regression. [Decision](https://github.com/volcano-sh/kthena/pull/2381)

Historical review prompts, **not** assertions about main:

- [Overlapping selectors](https://github.com/volcano-sh/kthena/pull/2370#discussion_r5095202077): if two ModelServers select the same Pod with different engines and ports, trace both fields to the same winning declaration, including static endpoint overrides.
- [Draining Pod](https://github.com/volcano-sh/kthena/pull/2370#discussion_r5095202088): compare forward membership, reverse bindings and eligibility after A is removed while B starts matching. Tracking is not scheduling.
- [Delayed status](https://github.com/volcano-sh/kthena/pull/2378#discussion_r5095286796): delete/recreate a referenced profile before an earlier status write reaches the informer. Identify what requeues after a same-generation update; check resync before claiming permanent divergence.
- [Idle expiry](https://github.com/volcano-sh/kthena/pull/2381#discussion_r4907642707): let a peer disappear, then send no traffic past the TTL. Check the first local scheduling decision, not just the remote key's expiry.
- [Queue wakeup](https://github.com/volcano-sh/kthena/pull/1853#discussion_r4281073367): let one Pod report capacity and another stall. Does waking eligible work wait for the whole scrape round?
- [Retry history](https://github.com/volcano-sh/kthena/pull/1369#discussion_r3592338776): trace failure → success → failure for the same key. `Done` and `Forget` have different effects on rate-limited retries.
