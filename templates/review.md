---
# verified: {}  # independently checked obligation ID to reviewed revision
status: complete                 # complete | halt
promoted: []                     # distinct local M/L IDs
resolved: []                     # prior own verified citations
continued: []                    # [{prior: "tasks/.../reviews/api.md#H1", current: H2}]
duplicate_links: []              # earlier rounds only, see spec §19
halt_reason: null                # plan-flaw | blocked | needs-human (only when halting)
reviewer: review
focus: General correctness and quality
verdict: changes                 # approve | changes | reject
rejection: null                  # blocked | poor-attempt (only when verdict is reject)
# non_repairable: [H1]  # optional, explain each flagged critical or high below
findings:
  critical: 1
  high: 1
  medium: 0
  low: 1
finished: 2026-11-25T15:00
---

# Review: 001-example, attempt 1, round 1 (review)

## Summary

The overall assessment in a few sentences.

## Findings

### C1 [critical] Short title
- **Where:** `ws:api/src/billing/invoice.py:42`
- **Problem:** What's wrong and why it matters.
- **Suggested fix:** What would resolve it.

### H1 [high] Short title
- **Where:** …
- **Problem:** …
- **Suggested fix:** …

### L1 [low] Short title
- …

## Earlier findings

(Round 2+.) For each of your earlier critical and high findings: resolved, still open (and
why), or dropped (the worker's reasoning holds).

## Rejection

(Only if rejecting.) What went wrong and what a fresh attempt should do differently.

## Notes

Out-of-scope observations. These aren't findings.
