# Controllers: prove convergence

Map desired state → informer events → workqueue → store → API write → observed state. A transient mismatch is expected; identify the next event, retry or periodic resync that can repair it. For multi-replica behavior distinguish leader-only startup from per-process initialization.

- [ModelServing](https://github.com/volcano-sh/kthena/pull/800): compare `pkg/model-serving-controller/controller/model_serving_controller.go` (`scaleUpRoles`, Pod callbacks) with `datastore/store.go` (`AddServingGroup`, `AddRole`). Interleave a Pod event before the reconcile write. Locking individual methods does not guarantee idempotence: check that replay cannot regress a running role or create a duplicate Pod. Distinguish a genuinely new revision.
- [Event recorder](https://github.com/volcano-sh/kthena/pull/2574): verify the recorder scheme recognizes the emitted object without mutating a shared client-go scheme during construction. Check actual event references, not just the constructor's error.
- [Webhook startup](https://github.com/volcano-sh/kthena/pull/2543): follow both binaries into `pkg/webhook/cert/secret.go`. Check late configuration creation, stale resource versions on retry and context cancellation during startup. Confirm a fresh read after conflict; normal shutdown should not become a fatal startup error.

For an E2E change, distinguish waiting for an observed condition from simply weakening an assertion. Trace the same Helm configuration the test installs.

- [Progress vs rollout](https://github.com/volcano-sh/kthena/pull/1626#discussion_r3860180365): keep the template revision constant and change only replicas. Check the externally reported condition as well as reconciled resources.
- [Counterexample](https://github.com/volcano-sh/kthena/pull/1525#discussion_r3764436829): `{0,5}` with four desired groups exposes a difference between count and contiguous ordinals. The discussion disputed whether contiguity was required. Find a consumer or stated contract before calling a gap a defect.
