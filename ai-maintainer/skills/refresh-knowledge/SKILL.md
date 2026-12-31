---
name: refresh-knowledge
description: Check Kthena knowledge drift or explicitly refresh the ai-maintainer source cards against upstream main. Not for routine PR reviews.
---

Input `$ARGUMENTS`: path to a full local volcano-sh/kthena Git clone, optionally `--update` and a path to the scripts/ai-maintainer source directory.

1. Verify the upstream remote, fetch main without changing branches, then resolve its SHA. Run `python3 <plugin>/skills/review-pr/review.py drift CLONE SHA` using the plugin root two directories above this SKILL.md. Default is report only. If history is incomplete, request a full clone, never advance the baseline.
2. Only with `--update`, use the **source checkout**, not the installed plugin copy. Run drift there as well. Inspect the indicated commit range, actual callers, tests and current upstream contribution rules. For new directories check the path mapping. Separate historical examples from current guarantees. Update only affected cards and their evidence links; add a regression case for meaningful new failure modes.
3. Advance `knowledge/baseline` to the full SHA only after all impacted areas are reconciled. Run drift again, the README checks and affected replay cases. Report changed assumptions and remaining gaps. Never push, publish or reinstall without a request.
