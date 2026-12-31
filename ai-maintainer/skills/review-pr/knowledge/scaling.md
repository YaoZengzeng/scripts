# Autoscaling: separate recommendation and policy

Follow metric collection → `pkg/autoscaler/algorithm/recommendation.go` → `revision.go` → actual scale write. Compare current replicas, desired value, policy bounds and history at the same instant.

- [Missing metric](https://github.com/volcano-sh/kthena/pull/2435): with two configured signals, let one be unavailable. Test the other separately recommending 3 or 8 at current 5. Missing input should not authorize shrinking; growth can still be justified. Distinguish all missing (`skip`), measured zero and unready instances. Check how the collector represents each.
- [Stable scale-up](https://github.com/volcano-sh/kthena/pull/2463): check representable inputs against the API validation, then inspect the width of each intermediate **before** division, addition and clamping. Test both policy selectors; an overflowing limit can appear as no scale-up after a final lower bound.

For timing changes, trace which history sample is used after a reconcile retry and whether the same observation advances a window twice. Avoid reporting hypothetical oscillation without a concrete sequence of observations and resulting replica counts.

[Defaults](https://github.com/volcano-sh/kthena/pull/2062#discussion_r4637578352): omit the entire behavior block and compare CRD and webhook defaulting to the algorithm's enable predicate. A duration change from zero to positive may enable panic mode, not just tune its window.
