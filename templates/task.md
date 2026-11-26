---
id: 001-example
title: Short title
type: worker
depends_on: []
inputs:                          # everything the worker needs besides context
  - ws:api/src/billing/          # a workspace path
  - tasks/000-plan/output/plan.md
outputs:                         # deliverables, under this task's output/
  - tasks/001-example/output/design.md
workspaces: [api]                # workspaces this task may change
reviewers:
  - name: review
    type: reviewer
    focus: General correctness and quality against the task's goal
# model: opus                    # optional overrides
# effort: high
# max_rounds: 3
---

# Short title

## Goal

What this task achieves, and why it matters to the job.

## Instructions

What to do, in enough detail that a worker starting with only this file, its inputs and
context can do it.

## Done when

- Concrete, checkable criteria. Reviewers judge against these.
