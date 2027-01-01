---
id: 20261125-1430-example
project: example-project
title: Short title
status: running            # running | halted | done | abandoned
harness_version: <git commit of the harness repo when the job was created>
# Vendored only, replace these comments with actual values before first save.
# branch: "job-example"
# harness_tree: <git rev-parse HEAD:workhorse>
created: 2026-11-25T14:30
updated: 2026-11-25T14:30
current_task: 000-plan     # null when none is running
# plan_imported: true     # only for an explicitly imported plan
halt: null
# halt:
#   reason: error          # blocked | attempts-exhausted | plan-flaw | needs-human | error
#   task: 003-write-migrations
#   detail: tasks/003-write-migrations/attempts/01/rounds/02/reviews/security.cli.superseded-failed-20261125-161205/status.json
#   superseded:            # every halting run's superseded brief path; [] if none. Written before the renames.
#     - tasks/003-write-migrations/attempts/01/rounds/02/reviews/security.brief.superseded-failed-20261125-161205.md
#   provider: codex        # failures only (CLI, or a native invalid output): the provider that failed
#   category: usage-limit  # failures only: missing-binary | not-logged-in | usage-limit | bad-request | refused | invalid-output | launch-error | crash
#   log: tasks/003-write-migrations/attempts/01/rounds/02/reviews/security.cli.superseded-failed-20261125-161205/events.jsonl
#                          # failures only: CLI events.jsonl; null for a refusal or a native run
tasks:
  - id: 000-plan
    status: running        # pending | running | done | rejected (a person sets pending to reset a task)
    attempt: 1
    round: 1
---

# Short title

## Log

Append one line per event: time, task, what happened. Oldest first.

- 2026-11-25T14:30 job created
