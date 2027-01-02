---
applied_amendments: []  # ordered IDs and corresponding checks
status: complete                 # complete | halt
checks: []                       # optional workspace slug scopes each command
#  - {workspace: api, command: "make test", revision: "api dirty abc123 + patch digest", outcome: failed, evidence: work.md}
halt_reason: null                # plan-flaw | blocked | needs-human
workspace_changes:               # precise enough to undo
  - workspace: api
    branch: job/20261125-1430-example
    commits: [abc1234]
    files: [src/billing/invoice.py, tests/test_invoice.py]
finished: 2026-11-25T14:50
---

# Work: 001-example, attempt 1, round 1

## Summary

What was done, briefly.

## Outputs

- `tasks/001-example/output/design.md`: what it is.

## Answers to findings

(Round 2+.) One entry per critical or high finding not deferred:

- `attempts/01/rounds/01/reviews/review.md#H1`: **fixed**. How.
- `attempts/01/rounds/01/reviews/review.md#C1`: **not fixed**. Why.

## Learnings

Anything a future job in this project should know.

## Halt

(Only if halting.) What's wrong and what a person needs to decide.
