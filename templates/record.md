---
# book records obligations and the handoff snapshot
task: 001-example
status: done                     # done | rejected
attempts: 1
rounds: 2
carried_findings:                # open high/critical findings, plus medium/low from the final round
  - tasks/001-example/attempts/01/rounds/02/reviews/security.md#H1
runs:                            # every run of the task, superseded ones included, in start order
  # Generated entries also include identity, succeeded output sha256 and work checks.
  - brief: tasks/001-example/attempts/01/rounds/01/work.brief.md
    kind: work
    provider: claude
    model: sonnet
    effort: default
    launch: native
    launch_reason: native
    result: succeeded            # succeeded | superseded-interrupted | superseded-failed | superseded-halt | incomplete (legacy .incomplete- brief)
                                 # fields a legacy brief lacks are null; runs under *.reset-* are not listed
  - brief: tasks/001-example/attempts/01/rounds/01/reviews/review.brief.md
    kind: review
    reviewer: review
    provider: codex
    model: default
    effort: default
    launch: cli
    launch_reason: provider-differs
    result: succeeded
finished: 2026-11-25T15:30
---

# Record: 001-example

How the task ended, in one line per attempt. Written by the orchestrator from the files;
no judgment.
