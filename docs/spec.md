# Harness specification

This is the authoritative description of the harness. Other files (the orchestrator
instructions, subagent types, templates) apply it; when they disagree, this file wins.

## 1. Principles

1. **The orchestrator only orchestrates.** It creates and updates harness state, starts
   runs and applies the rules in this document. It does no work: no planning, no
   reviewing, no judging output, no editing workspaces.
2. **All work happens in runs.** A run is exactly one subagent execution.
3. **The filesystem is the only channel.** A run's instructions are written to disk before
   it starts, and its results are written to disk before it ends. A subagent's chat reply
   is never used as information.
4. **Judgment is a run.** The orchestrator applies fixed rules. When a decision needs
   judgment, or the rules don't clearly apply, it starts a *decider* run.
5. **Everything is recorded.** Files are never deleted. They may be moved (e.g. a rejected
   attempt's output is archived), but history is kept.
6. **A plan is frozen while its job is running.** Nothing inside a job can change the plan.
   A person, or an agent outside the job, may edit it while the job is halted.
7. **Runs stay small.** Each run should fit in one focused session. Large work is split
   into tasks, not crammed into one run.

## 2. Concepts

| Term | Meaning |
|---|---|
| **Context** | Knowledge for agents to read. *Global* context belongs to the user and lives in the data root; the harness doesn't define what's in it. *Project* context is shared by a project's jobs. Jobs never write to context. |
| **Project** | A container for related jobs, with its own context, its own subagent types and zero or more workspaces. Every job belongs to a project; jobs with no natural project go in `_default`. |
| **Workspace** | The thing a project's jobs work on and change: a git repo, a sqlite file, a folder of documents. Workspaces live outside the harness and are referenced by the project, not contained in it. |
| **Job** | An execution of a plan: the plan plus live state. One job, one plan. |
| **Plan** | A DAG of tasks, written by a planner run. It belongs to one job. Copying it means a new plan for a new job. |
| **Task** | A goal-level unit of work: instructions, inputs, outputs, a work type and zero or more reviewers. Done through up to 2 attempts. |
| **Attempt** | One try at a task, made of up to 3 rounds. |
| **Round** | One work run, then that round's review runs (all reviewers run in parallel), then possibly a decider run. |
| **Run** | One subagent execution. Kinds: `work`, `review`, `decide`. |
| **Subagent type** | A named set of standing instructions for a run, plus a default model and effort. |

## 3. Locations

- **Harness repo**: this repository. It holds the spec, the built-in subagent types and
  the templates. Users *use* the harness; they don't keep their data in it.
- **Data root**: the user's own files. Default `~/.harness`; overridden by the
  `HARNESS_HOME` environment variable.
- **Config**: `<data root>/config.md`. Its frontmatter records where the harness repo is,
  plus defaults (see `templates/config.md`).

```
<data root>/
  config.md
  context/                  global context (user-owned, any markdown)
  types/                    user-level subagent types
  projects/
    _default/               the "no project" project (no context, no workspaces)
    <project>/
      project.md            name, workspaces, defaults
      context/              project context
      types/                project-level subagent types
      jobs/
        <job-id>/
          job.md            job state (written only by the orchestrator)
          request.md        what was asked, verbatim
          plan.md           the frozen plan (once planning is done)
          tasks/
            <task-id>/
              task.md       the task definition
              output/       the task's deliverables (current attempt)
              record.md     final record (written when the task ends)
              attempts/
                01/
                  rounds/
                    01/
                      work.brief.md    work.md
                      reviews/
                        <reviewer>.brief.md    <reviewer>.md
                      decision.brief.md    decision.md   (only if a decider ran)
                    02/ …
                  rejected-output/     archived output/ if this attempt was rejected
                02/ …
```

## 4. Names and IDs

- **Project**: lowercase-hyphenated slug, e.g. `billing-api`.
- **Job**: `YYYYMMDD-HHMM-<slug>`, local time when created, e.g. `20261125-1430-add-auth`.
- **Task**: `NNN-<slug>`, numbered in plan order starting at `001`, e.g. `003-write-migrations`.
  The planning task is always `000-plan`.
- **Attempt, round**: two digits, `01`, `02`, ….
- **Reviewer**: a slug unique within its task, e.g. `infosec`, `architecture`, `review`.
- **Finding**: an ID unique within its review file: the severity initial plus a number,
  e.g. `C1`, `H2`, `M1`, `L3`. Cite a finding as `<review file path>#<ID>`.

## 5. Paths

Paths in harness files are **relative to the job directory**, unless they start with one
of these prefixes:

| Prefix | Root |
|---|---|
| `ws:<name>/` | the named workspace from `project.md` |
| `project:` | the project directory |
| `data:` | the data root |
| `harness:` | the harness repo |

Absolute paths are allowed but discouraged. A task's own deliverables go in
`tasks/<task-id>/output/`. Downstream tasks refer to them by that path.

## 6. File formats

Every harness file is Markdown. **Anything the orchestrator decides on goes in YAML
frontmatter**; everything else goes in the body. The templates in `templates/` are
canonical; this section summarizes them.

| File | Written by | Key frontmatter |
|---|---|---|
| `config.md` | user | `harness_path`, `defaults.model`, `defaults.effort`, `defaults.max_rounds`, `defaults.max_attempts` |
| `project.md` | user / orchestrator at setup | `name`, `workspaces` (name, path, kind, notes), `defaults` |
| `job.md` | orchestrator only | `id`, `project`, `status`, `harness_version`, `created`, `updated`, `current_task`, `halt` |
| `request.md` | orchestrator (verbatim from user) | `job`, `received` |
| `plan.md` | planner run | `job`, `tasks` (the DAG: id, title, type, depends_on, reviewers, model, effort, max_rounds) |
| `task.md` | planner run | `id`, `title`, `type`, `model`, `effort`, `depends_on`, `inputs`, `outputs`, `workspaces`, `reviewers`, `max_rounds` |
| `*.brief.md` | orchestrator | `run`, `job`, `task`, `attempt`, `round`, `type_file`, `model`, `effort`, `started` |
| `work.md` | work run | `status` (`complete` or `halt`), `halt_reason`, `workspace_changes`, `finished` |
| `<reviewer>.md` | review run | `status`, `reviewer`, `focus`, `verdict`, `rejection`, `findings` (counts per severity), `finished` |
| `decision.md` | decider run | `status`, `decision`, `rejection`, `finished` |
| `record.md` | orchestrator | `task`, `status`, `attempts`, `rounds`, `carried_findings` |

The `.brief.md` file is written before a run starts; the run's output file (same name
without `.brief`) is written by the run. A brief with no matching output that has a
`status` means the run didn't finish (see §11).

## 7. Subagent types

A type is a Markdown file: frontmatter (`name`, `description`, `model`, `effort`) and a
body of standing instructions. There are three layers:

1. **Built-in**: `harness:types/`. These are part of the harness.
2. **User**: `data:types/`.
3. **Project**: `project:types/`.

A type name resolves to the most specific layer that has it: project, then user, then
built-in. To force a layer, qualify the name: `builtin:reviewer`, `user:reviewer`,
`project:reviewer`.

Built-in types: `planner`, `plan-reviewer`, `worker`, `reviewer`, `decider`.

### Model and effort

Use aliases (`sonnet`, `opus`, `haiku`), not exact model IDs, so "latest" stays latest.
`effort: default` means the runtime's default effort. Precedence, highest first:

1. The task (or the reviewer entry within the task)
2. The subagent type
3. `project.md` defaults
4. `config.md` defaults
5. The harness default: `model: sonnet`, `effort: default`

Choosing models and efforts for types is a human decision made when the type is defined.
The planner may set them per task when there's a reason to.

## 8. Job lifecycle

| Status | Meaning |
|---|---|
| `running` | Being worked on (or ready to be picked up again). |
| `halted` | Stopped; needs a person. `halt` records why (§10). |
| `done` | Every task is done. |
| `abandoned` | A person decided to stop it for good. |

A job starts with only `000-plan` in `tasks/`. That task's work type is `planner` and its
reviewer is `plan-reviewer`, and it follows the same rules as any other task. When it
finishes, the orchestrator **publishes the plan**: it copies `000-plan/output/plan.md` to
the job's `plan.md` and each `000-plan/output/tasks/<id>.md` to `tasks/<id>/task.md`.
From then on the plan is frozen.

The orchestrator then runs tasks one at a time in plan order. A task is runnable when it
is `pending` and every task in its `depends_on` is `done`. When no task remains, the job
is `done`.

## 9. Task lifecycle

| Status | Meaning |
|---|---|
| `pending` | Not started. |
| `running` | Has an attempt in progress. |
| `done` | Finished; possibly with carried-forward findings. |
| `rejected` | Rejected with no attempts left, or rejected as `blocked`. This halts the job. |

### Rounds

Each round:

1. **Work run.** In round 1 the worker does the task. In later rounds it revises, and
   answers every critical or high finding from the previous round (fixed, and how; or not
   fixed, and why). Findings the decider deferred don't need answers.
2. **Review runs**, if the task has reviewers. All reviewers run **in parallel**, and every
   reviewer reviews every round. The orchestrator waits for all of them before reading any.
3. **Apply the rules below.** This may need a decider run.

A task with no reviewers is `done` after its first successful work run.

### Severity

Defined in `docs/severity.md`. In short: **critical** (must fix), **high** (should fix),
**medium** (nice to have), **low** (nitpick). Medium and low never hold up a task.

### Rules after each round

Let `R` be this round's number and `max` the task's `max_rounds` (default 3). Check the
rows in order and apply the first that matches.

| # | Condition | Action |
|---|---|---|
| 1 | Any review has `verdict: reject` | Rejection (below) |
| 2 | Any critical finding and `R < max` | Next round |
| 3 | Any critical finding and `R = max` | Decider: `proceed` (carry findings forward) or `reject` |
| 4 | Any high finding and `R < max` | Decider: `revise` (next round) or `proceed` (carry forward) |
| 5 | Any high finding and `R = max` | Task done; carry the high findings forward |
| 6 | Otherwise | Task done; record medium and low findings |

If a review file is malformed, or the rules don't clearly apply, start a decider run and
follow its `decision`.

**Carried-forward findings** are listed in the task's `record.md` as citations. They are
for later tasks and people to pick up; nothing in the job acts on them automatically.

### Rejection

A rejection (from a reviewer, or a decider) has a type:

- **`blocked`**: the task can't be completed because of the state earlier work left it in,
  or because its inputs are wrong. **The task is rejected and the job halts.** No retry.
- **`poor-attempt`**: the approach didn't work well enough to fix. If this was attempt 1,
  **retry**. If it was attempt 2 (or `max_attempts`, default 2), the task is rejected and
  the job halts.

If reviewers disagree on the type, `blocked` wins.

**Retry:** the orchestrator moves `output/` to `attempts/<NN>/rejected-output/` and starts
attempt `NN+1`, round 1. Its work brief gives the original task plus the rejecting
reviews as reasons to read, and tells the worker:
- not to read the rejected output or the earlier `work.md`, so it starts fresh rather than
  repeating the old approach;
- to undo the earlier attempt's workspace changes first (they're listed in the earlier
  `work.md` frontmatter field `workspace_changes`, which the worker may read for that
  purpose only), unless the rejection says to keep something.

## 10. Halting

A job halts when:

- a task is rejected (§9);
- a run writes `status: halt` with a `halt_reason`, for example because the plan is wrong
  or the task can't be done as written. Any run can do this. Halting is how a frozen plan
  gets changed: the job stops and a person decides;
- the orchestrator hits a situation the rules and a decider can't resolve.

The orchestrator records the reason in `job.md` (`halt.reason`, `halt.task`, `halt.detail`
with a citation) and stops. Reasons: `blocked`, `attempts-exhausted`, `plan-flaw`,
`needs-human`, `error`.

**Resuming a halted job:** a person may edit `plan.md` and `task.md` files, add or reset
tasks, then set `status: running` and note what they changed in the job log. Completed
tasks stay done unless the person resets them to `pending`.

## 11. Starting, resuming and recovery

The orchestrator always starts a session the same way, so starting fresh and resuming are
the same thing:

1. Read `config.md` and the job's `job.md`.
2. For every `*.brief.md` in the job without a matching output file that has a `status`:
   the run crashed or was interrupted. Rename any partial output to
   `<name>.incomplete-<YYYYMMDD-HHMM>.md` and run it again with a new brief that notes the
   earlier run was interrupted (so a worker checks the workspace for half-made changes).
3. Make `job.md` match the files on disk (statuses, current task, round).
4. Carry on with the next step.

## 12. Concurrency

- One job runs at a time.
- One task runs at a time within a job.
- Within a round, all review runs execute in parallel. Everything else is sequential.
- Only the orchestrator writes `job.md`, briefs and `record.md`. Runs write only their own
  output file, their task's `output/` and the workspaces their task names.

## 13. Workspaces and conflicts

Two jobs that would change the same workspace in conflicting ways should be **one job**,
so its plan can order the work. For git repos, tasks may use worktrees or branches when
the plan calls for it. A general solution is deferred.

Work runs record what they changed in each workspace (`workspace_changes` in `work.md`:
commits, branches, files) so a retry or a person can undo it.

## 14. Context and learning

Runs read global and project context. **No run writes to context.** Work runs record
things worth keeping under *Learnings* in `work.md`. A later "learn" process may review job
records and update context; it is not part of the harness yet.

## 15. Deferred

- Concurrent jobs and concurrent tasks
- Generalized workspace conflict handling
- A code orchestrator (and the precise procedure it would need)
- A deterministic plan validator
- Compacting job history
- Learning and updating context from job results
