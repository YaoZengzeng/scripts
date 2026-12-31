# Documentation: test the reader's path

Start with the version and installation command on the page. Compare the rendered example with the effective runtime behavior, not just another paragraph. A proposal can describe future behavior; a released guide should not imply it is available.

- [Version skew](https://github.com/volcano-sh/kthena/pull/2393#discussion_r4913080265): when the guide installs a release but explains main, supply conflicting namespace flag and template values. Check which wins in the installed binary.
- [Scope](https://github.com/volcano-sh/kthena/pull/2303#discussion_r4853889164): when a queue is per model but routing selects a backend later, distinguish aggregate capacity from the capacity of the eventual destination. Check the order of selection before accepting a per-backend guarantee.
- [API vs behavior](https://github.com/volcano-sh/kthena/pull/2092#discussion_r4689255762): find the writer of a new status field or the consumer of a knob. Schema acceptance alone is not feature availability.
- [Threshold direction](https://github.com/volcano-sh/kthena/pull/2037#discussion_r4581311419): try below, equal and above. A deliberately bounded rebuild may protect large queues; do not infer an inverted comparison from a name.
- [Streaming](https://github.com/volcano-sh/kthena/pull/2438#discussion_r4939989110): one choice per SSE event does not imply one choice per request. Test interleaved events before documenting an attribution rule.

Report the first reproducible mismatch and user impact; avoid copy edits or duplicating a single error across generated pages.
