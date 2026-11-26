---
run: work                        # work | review | decide
job: 20261125-1430-example
task: 001-example
attempt: 1
round: 1
reviewer: null                   # reviewer name, for review runs
type_file: harness:types/worker.md
model: sonnet
effort: default
output: tasks/001-example/attempts/01/rounds/01/work.md
started: 2026-11-25T14:35
---

# Brief

1. Read `harness:docs/runs.md`, then `type_file`.
2. Read the task: `tasks/001-example/task.md`.
3. <Run-specific notes, for example:>
   - Review focus: <focus>                                  (review runs)
   - Previous round's reviews: <paths>                      (work runs, round 2+)
   - Decider rulings to follow: <path>                      (work runs after a decider)
   - Rejected attempt: read these reasons: <paths>; don't read the rejected output or the
     earlier work.md except its workspace_changes            (retries)
   - The previous run of this step was interrupted: <path>  (recovery)
   - The question: <what to decide, and which situation>    (decide runs)
4. Write your output to the `output` path above, last.
