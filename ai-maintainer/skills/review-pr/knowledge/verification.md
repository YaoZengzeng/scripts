# Tests and benchmarks: find a wrong implementation that still passes

Ask which alternative outcome the assertion rules out. Prefer one discriminating input to more copies of the same happy path.

- [Global rate limit](https://github.com/volcano-sh/kthena/pull/660#discussion_r2731595186): a single port-forward can hit one replica even with three running. Independently address replicas; a local-only limiter must fail the global test.
- [Fairness](https://github.com/volcano-sh/kthena/pull/2361#discussion_r4897379868): hold request count equal while varying tokens; make arrival order favor the wrong policy. Distinguish cost-based ordering from FIFO and request count.
- [Race isolation](https://github.com/volcano-sh/kthena/pull/1921#discussion_r4421260460): a filter may accidentally synchronize the path under test. Identify whether the old implementation would fail without incidental serialization. Do not rely on repetition alone.
- [Existing coverage](https://github.com/volcano-sh/kthena/pull/2078#discussion_r4661115038): check the public consumer first. A second registry-name assertion may add no protection; a distinct error contract can.
- [Lifecycle](https://github.com/volcano-sh/kthena/pull/2334#discussion_r4869154715): a suite-wide tunnel may still point to a replaced Pod. Check the actual destination after a restart. For [cold-start comparisons](https://github.com/volcano-sh/kthena/pull/1285#discussion_r3619142942), deletion requested is not deletion complete.
- [Environment](https://github.com/volcano-sh/kthena/pull/2487#discussion_r4996164967): if fixtures publish a fixed topic, pin the subscriber filter too. Only flag inherited settings that can actually change this assertion.
