---
status: complete
decision: revise                 # revise | proceed | reject | halt
# dismissed_findings: []          # job-relative citations, explain each dismissal
rejection: null                  # blocked | poor-attempt (only when rejecting)
halt_reason: null                # only when halting
finished: 2026-11-25T15:05
---

# Decision: 001-example, attempt 1, round 1

## Question

What was asked, in one line.

## Rulings

One per open critical and high. Give general fixes and regression cases for criticals.
Justify each deferral or carry. Never defer plan highs. From round two explain
recurrence across rounds and tasks, including at the limit.

- `reviews/review.md#H1`: **fix**. Why.
- `reviews/security.md#H1`: **defer**. Why.

## Reasoning

Why this decision.
