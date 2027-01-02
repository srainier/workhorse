---
# Explain each proposed carry. Project authority is checked separately.
status: complete
duplicate_links: []              # [{left: "tasks/.../a.md#H1", right: "tasks/.../b.md#H1", reason: "same interface"}]
decision: proceed                # revise | proceed | reject | halt
rejection: null                  # blocked | poor-attempt when rejecting
halt_reason: null                # only when halting
dismissed_findings: [tasks/001-example/attempts/01/rounds/02/reviews/security.md#H1]
rulings:
  - finding: tasks/001-example/attempts/01/rounds/02/reviews/security.md#H1
    action: dismiss
    reason: The validator already refuses nonpositive counts.
    counterevidence: src/validate.py:42
  - finding: tasks/001-example/attempts/01/rounds/02/reviews/api.md#H1
    action: carry
    reason: Legacy clients retain the supported fallback through migration.
recurrence: Neither issue repeats a cause in earlier reviews or carried findings.
finished: 2026-11-25T15:05
---

# Decision

This example is an ordinary task at the limit. Give each critical and high
its own finding, action and concrete reason. At the limit use carry only
for ordinary proceed, otherwise reject or halt matching the decision.
For every dismiss include path:line counterevidence and the exact citation
in dismissed_findings. From round two include recurrence in frontmatter.

## Reasoning

Explain the question, evidence and overall choice. Before the limit specify
fixes, general remedies and regression cases, or justify ordinary high deferral.
