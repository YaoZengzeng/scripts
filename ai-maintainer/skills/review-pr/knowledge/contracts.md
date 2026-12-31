# Contracts: validate a reachable deployment

Trace `pkg/apis/` → generated CRD/client → admission/defaults → controller/router consumer. Compare omission, explicit false/zero and invalid inputs. Check the defaults in `pkg/kthena-router/filesource/` separately: standalone loading does not imply an admission webhook ran. Use current `AGENTS.md` and `CONTRIBUTING.md` for generation and documentation requirements.

- [Watch scope](https://github.com/volcano-sh/kthena/pull/2335): follow Helm values → rendered config → informer filtering → selected ModelServers → Pod selectors → metrics. Resource labels and workload labels are distinct. Check selector removal on relabel, and which modes actually support scoping.
- [Disabled router](https://github.com/volcano-sh/kthena/pull/2539): compare rendered resource sets under `charts/kthena/charts/networking/templates/kthena-router/`, not just Deployment replicas. Check ancillary config, services and bindings while retaining resources shared with enabled components.
- [Release boundary](https://github.com/volcano-sh/kthena/pull/2551#discussion_r5095129638): before asking for a compatibility alias, check whether the old field shipped in a relevant release. Verify tags, documented promises and actual upgrade paths; do not infer a migration burden from main alone.

For generated, documentation or test-only changes, identify the source of truth. Avoid separate comments for artifacts that all follow from one source change. Prefer one concrete affected user path over a generic missing-test request.
