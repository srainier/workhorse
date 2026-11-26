---
id: 20261125-1430-example
project: example-project
title: Short title
status: running            # running | halted | done | abandoned
harness_version: <git commit of the harness repo when the job was created>
created: 2026-11-25T14:30
updated: 2026-11-25T14:30
current_task: 000-plan     # null when none is running
halt: null
# halt:
#   reason: blocked        # blocked | attempts-exhausted | plan-flaw | needs-human | error
#   task: 003-write-migrations
#   detail: tasks/003-write-migrations/attempts/01/rounds/02/reviews/review.md
tasks:
  - id: 000-plan
    status: running        # pending | running | done | rejected
    attempt: 1
    round: 1
---

# Short title

## Log

Append one line per event: time, task, what happened. Oldest first.

- 2026-11-25T14:30 job created
