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
    # Optional overrides; must match the task file:
    # model, effort, claude, codex, max_rounds
    # provider, launch (work run only), review_provider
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
        # provider, launch, model, effort, claude, codex: optional, per reviewer
---

# Plan: <job title>

## Approach

How the work is broken down, and why.

## Order and dependencies

Why the tasks are ordered this way. Note any workspace files several tasks touch.

## Risks

What could go wrong, and how the plan guards against it.

## Evidence and contracts

Cite verified workspace facts and separate assumptions. Map request items to
tasks, each producer to its consumers and prerequisite checks. Explain schema,
path and ownership agreement and how later edits preserve earlier guarantees.
