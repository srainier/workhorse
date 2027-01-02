---
# Preserve the original contract. Apply changes through spec §20.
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
  # Keep this roster through every revision, including previously clean roles.
  - name: review
    type: reviewer
    focus: General correctness and quality against the task's goal
    # provider: other            # optional: claude | codex | orchestrator | other | same
    # launch: auto               # optional: auto | native | cli
    # model: opus                # optional, also claude: {...}, codex: {...}
# Optional overrides (must match this task's entry in plan.md):
# provider: claude               # work run only: claude | codex | orchestrator
# review_provider: other         # this task's reviews: other | same | claude | codex
# launch: auto                   # work run only: auto | native | cli
# model: opus                    # work and decide runs
# effort: high
# claude: {model: opus, effort: high}
# codex: {model: default, effort: default}
# max_rounds: 3
---

# Short title

## Goal

What this task achieves, and why it matters to the job.

## Instructions

What to do, in enough detail that a worker starting with only this file, its inputs and
context can do it.

## Contracts

Name input producers, prerequisite checks, owned output paths, interface, schema,
behavior and downstream consumers. Identify any shared edits.

## Done when

- Verification steps and concrete expected results. Reviewers judge against these.

## Answers

(Only if a run halted with `needs-human`.) Written by a person while the job is halted: the
superseded output that asked, then each answer. The next run of that step is pointed here.
Answers survive a reset of the task (spec §10.2); remove those that no longer apply.
