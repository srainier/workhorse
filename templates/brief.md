---
# book includes obligations and ordered amendments when applicable
run: work                        # work | review | decide
# book adds identity and the applicable roster, schedule or input hashes.
job: 20261125-1430-example
task: 001-example
attempt: 1
round: 1
reviewer: null                   # reviewer name, for review runs
type_file: harness:types/worker.md
provider: claude                 # claude | codex (from harness-run resolve)
model: sonnet                    # default = no model passed
effort: default                  # default = no effort passed
launch: native                   # native | cli
launch_reason: native            # provider-differs | launch-cli | codex-workspace | native-model | native-effort | native
output: tasks/001-example/attempts/01/rounds/01/work.md
output_mode: write               # write | return (return = CLI review or decide run)
started: 2026-11-25T14:35
---

# Brief

1. Read `harness:docs/runs.md`, then `type_file`.
2. Read the task: `tasks/001-example/task.md`.
3. <Run-specific notes, for example:>
   - Review focus: <focus>                                  (review runs)
   - For plan work and independent plan review include the Planning checks from orchestrator.md.
   - Previous round's reviews: <paths>                      (work runs, round 2+)
   - Decider rulings to follow: <path>                      (work runs after a decider)
   - Rejected attempt: read these reasons: <paths>; don't read the rejected output or the
     earlier work.md except its workspace_changes            (retries)
   - Earlier runs of this step were superseded:             (any step that has them)
     - <brief path> (output <path or none>): <cause>, <halt_reason | decision: halt |
       failure category>
     Check the workspaces and the task's output/ for half-made changes from them, finish
     or undo them, record what you found, and include every surviving change in your
     workspace_changes. You may read a superseded work.md for its workspace_changes. (work runs)
     For needs-human: the questions are in <superseded output path>; the answers are under
     "## Answers" in tasks/001-example/task.md.
   - The question: <what to decide, and which situation>    (decide runs)
   - Decide runs: plan or ordinary, rounds left, all current and earlier task reviews,
     carried citations from completed tasks. From round two assess recurrence too.
     Use templates/decision.md version 2 rulings with finding, action and reason.
     List dismissals in dismissed_findings with path:line counterevidence in each
     dismiss ruling. Include recurrence in frontmatter from round two.
4. Output, by `output_mode`:
   - `write`: write your output to the `output` path above, last.
   - `return`: you can't write files. Your final response is the output file, frontmatter
     first; the harness writes it to the `output` path.
