---
job: 20261125-1430-example
tasks:
  - id: 001-example
    title: Short title
    type: worker                  # subagent type for the work run
    depends_on: []
    reviewers:
      - name: review
        type: reviewer
        focus: General correctness and quality against the task's goal
    # model, effort, max_rounds: optional overrides
  - id: 002-example
    title: Short title
    type: worker
    depends_on: [001-example]
    reviewers:
      - name: review
        type: reviewer
        focus: General correctness and quality
      - name: security
        type: reviewer
        focus: Security of the changes
---

# Plan: <job title>

## Approach

How the work is broken down, and why.

## Order and dependencies

Why the tasks are ordered this way. Note any workspace files several tasks touch.

## Risks

What could go wrong, and how the plan guards against it.
