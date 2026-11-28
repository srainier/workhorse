# Harness specification

This is the authoritative description of the harness. Other files (the orchestrator
instructions, run instructions, subagent types, templates, the launcher) apply it; when they
disagree, this file wins.

The harness runs on two **providers**, Claude and Codex, and can be orchestrated from either
runtime (Claude Code or Codex). Where the two behave differently, this file describes both.

## 1. Principles

1. **The orchestrator only orchestrates.** It creates and updates harness state, starts
   runs and applies the rules in this document. It does no work: no planning, no
   reviewing, no judging output, no editing workspaces.
2. **All work happens in runs.** A run is exactly one agent execution: a native subagent of
   the orchestrator, or a CLI process started by the launcher (§8).
3. **The filesystem is the only channel.** A run's instructions are written to disk before
   it starts, and its results are on disk before it counts as finished. A run's chat reply
   is never used as information, with one exception: a **captured run** (a CLI review or
   decide run, §8.3) cannot write files, so its final response *is* its output file, and the
   launcher writes it to the output path unchanged. Nothing else a run says is used. Live
   **progress** from CLI runs (§12.3) is relayed to the user for display only; nothing is
   decided from it.
4. **Judgment is a run.** The orchestrator applies fixed rules. When a decision needs
   judgment, or the rules don't clearly apply, it starts a *decider* run.
5. **Everything is recorded.** Files are never deleted. They may be moved or renamed (e.g. a
   rejected attempt's output is archived, a halting run is superseded), but history is kept.
6. **A plan is frozen while its job is running.** Nothing inside a job can change the plan.
   A person, or an agent outside the job, may edit it while the job is halted.
7. **Runs stay small.** Each run should fit in one focused session. Large work is split
   into tasks, not crammed into one run.
8. **Settings are computed, not composed.** Provider, model, effort and launch method are
   computed by `harness-run resolve` (§7), and CLI commands are built by the launcher
   (§8). The orchestrating model never composes CLI flags or applies precedence by hand.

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
| **Run** | One agent execution. Kinds: `work`, `review`, `decide`. Planning is a `work` run of task `000-plan`; plan review is a `review` run. |
| **Step** | One run slot in a round: `work`, `reviews/<reviewer>` or `decision`. A step has at most one current brief; earlier tries of it are superseded (§11.4). |
| **Subagent type** | A named set of standing instructions for a run, plus optional provider, launch, model and effort settings. |
| **Provider** | Whose models execute a run: `claude` or `codex`. |
| **Orchestrator** | The session applying `orchestrator.md`: a Claude Code session (orchestrator provider `claude`) or a Codex session (`codex`). The two are **co-equal**: either can start any job and resume a job the other started, because all state is in files. |
| **Launch method** | `native` or `cli`. A **native run** is a subagent spawned by the orchestrator's own runtime, so it is always on the orchestrator's provider. A **CLI run** is a `claude -p` or `codex exec` process started by the launcher. |
| **Launcher** | `bin/harness-run` in the harness repo (§8.1). It resolves settings for every run, and builds, starts, supervises and reports CLI runs. CLI flags are built only there. |
| **Output mode** | How a run's output file comes into being: `write` (the run writes it) or `return` (a captured run returns it as its final response and the launcher writes it). §8.3. |
| **Superseded run** | A run whose brief, `.cli/` directory and output were renamed aside (§11.4) so that it is no longer the step's current run. It is kept as a record and never used as a result. |

## 3. Locations

- **Harness repo**: this repository. It holds the spec, the built-in subagent types, the
  templates and the launcher. Users *use* the harness; they don't keep their data in it.
  - `bin/harness-run`: the launcher (§8.1); `lib/harness_run/`: its modules; `tests/`: its
    tests; `docs/cli/`: reference notes on both CLIs.
- **Data root**: the user's own files. Default `~/.harness`; overridden by the
  `HARNESS_HOME` environment variable for the orchestrator and for `resolve`, `wait`,
  `status`, `check-sandbox` and `init`. `start` and `run` take it only from `--data-root`
  (§9.6). It must not be inside a temporary directory or inside any directory named
  `projects`.
- **Config**: `<data root>/config.md`. Its frontmatter records where the harness repo is,
  where the CLIs are, and defaults (see `templates/config.md`). `harness_path` and `clis` are
  read only from `config.md`, never from `project.md`, a type, a task or a brief.

```
<data root>/
  config.md
  context/                  global context (user-owned, any markdown)
  types/                    user-level subagent types
  runtime/                  launcher-only; one directory per CLI run (§3.1)
    <run-id>/
      work/                 the CLI's working directory
      private/              files the CLI opens by path outside its sandbox (-o file)
  projects/
    AGENTS.md               entry point for a Codex orchestrator (from templates/projects-AGENTS.md)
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
                      work.brief.md    work.md    work.cli/ (CLI runs only)
                      reviews/
                        <reviewer>.brief.md    <reviewer>.md    <reviewer>.cli/
                      decision.brief.md    decision.md    decision.cli/   (only if a decider ran)
                      <superseded files, §11.4>
                    02/ …
                  rejected-output/     archived output/ if this attempt was rejected
                02/ …
```

### 3.1 Run directories (CLI runs)

Every CLI run, of every kind and provider, gets a fresh `<data root>/runtime/<run-id>/`,
created by the launcher, with two sibling directories, neither inside the other:

- `work/`: the CLI's working directory. Created empty; the launcher puts nothing in it (Codex
  loads an `AGENTS.md` and `.agents/skills` from its working directory even untrusted).
  Treat it as model-writable: it is writable for work runs, and the Claude Bash sandbox
  makes any working directory writable, for review runs too.
- `private/`: the files the CLI itself opens by path outside the model's sandbox, such as
  the Codex `-o` response file and any settings file not passed inline. It is outside
  **every** writable root of its run (working, staging and temp directories included), so
  the run cannot create, replace, rename or link anything in it.

A third sibling name, `stage/`, is reserved for staged writes. Task 001 showed they are not
needed on either CLI (§9.5), so the launcher never creates or grants `stage/`.

`runtime/`, `runtime/<run-id>/` itself and every other run's directories are never granted
to any run. A Codex orchestrator's sandbox cannot write `runtime/` (§9.7). Directories under
`runtime/` are never trusted by Codex. `<run-id>` is chosen by the launcher, unique and never
reused (`YYYYMMDD-HHMMSS-<8 hex digits>`), and recorded in the run's `status.json`.

### 3.2 The `<name>.cli/` directory

Each CLI run has a directory beside its brief, named after the output file without `.md`
(`work.cli/`, `reviews/<reviewer>.cli/`, `decision.cli/`). The launcher creates it fresh at
`start` and is the only writer. It holds:

| File | Contents |
|---|---|
| `command.txt` | The exact argv (shell-quoted), working directory and environment changes |
| `prompt.md` | The prompt sent on stdin |
| `events.jsonl` | The CLI's event stream, appended as it arrives |
| `stderr.log` | The CLI's stderr |
| `response.md` | The final response (captured runs; also kept for write-mode runs when available) |
| `status.json` | State and result, written atomically (§11.1) |
| `lock` | Held by the supervisor while it or its CLI process lives |

Native runs have no `.cli/` directory.

## 4. Names and IDs

- **Project**: lowercase-hyphenated slug, e.g. `billing-api`.
- **Job**: `YYYYMMDD-HHMM-<slug>`, local time when created, e.g. `20261125-1430-add-auth`.
- **Task**: `NNN-<slug>`, numbered in plan order starting at `001`, e.g. `003-write-migrations`.
  The planning task is always `000-plan`.
- **Attempt, round**: two digits, `01`, `02`, ….
- **Reviewer**: a slug unique within its task, e.g. `infosec`, `architecture`, `review`.
- **Finding**: an ID unique within its review file: the severity initial plus a number,
  e.g. `C1`, `H2`, `M1`, `L3`. Cite a finding as `<review file path>#<ID>`.
- **Run ID**: see §3.1.
- **Superseded names**: `<name>.brief.superseded-<cause>-<time>.md`,
  `<name>.cli.superseded-<cause>-<time>/` and `<name>.superseded-<cause>-<time>.md`, where
  `<cause>` is `interrupted`, `failed` or `halt` and `<time>` is `YYYYMMDD-HHMMSS` (§11.4).
- **Incomplete names**: `<name>.incomplete-<YYYYMMDD-HHMM>.md`, used by the launcher for an
  output file of a failed CLI run, and by earlier harness versions for partial output. Such
  files keep their names; they are never results and never count toward any limit.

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

Every harness file is Markdown. **Anything the orchestrator or launcher decides on goes in
YAML frontmatter**; everything else goes in the body. The templates in `templates/` are
canonical; this section summarizes them. Every field added for providers is optional, so
files written before it stay valid (§7.9).

| File | Written by | Key frontmatter |
|---|---|---|
| `config.md` | user (`harness-run init` creates it) | `harness_path`, `clis` (`claude`, `codex`: absolute path or `null`), `defaults`: `provider`, `review_provider`, `launch`, `model`, `effort`, `claude`, `codex`, `max_rounds`, `max_attempts` |
| `project.md` | user / orchestrator at setup | `name`, `description`, `workspaces` (name, path, kind, notes), `defaults` (same keys as `config.md` `defaults`) |
| type files | person | `name`, `description`, `provider`, `launch`, `model`, `effort`, `claude`, `codex` |
| `job.md` | orchestrator only | `id`, `project`, `title`, `status`, `harness_version`, `created`, `updated`, `current_task`, `halt` (`reason`, `task`, `detail`, and for CLI failures `provider`, `category`, `log`), `tasks` |
| `request.md` | orchestrator (verbatim from user) | `job`, `received` |
| `plan.md` | planner run | `job`, `tasks` (the DAG: `id`, `title`, `type`, `depends_on`, `reviewers`, and optional `provider`, `review_provider`, `launch`, `model`, `effort`, `claude`, `codex`, `max_rounds`) |
| `task.md` | planner run (orchestrator for `000-plan`) | `id`, `title`, `type`, `depends_on`, `inputs`, `outputs`, `workspaces`, `reviewers` (each: `name`, `type`, `focus`, optional `provider`, `launch`, `model`, `effort`, `claude`, `codex`), optional `provider`, `review_provider`, `launch`, `model`, `effort`, `claude`, `codex`, `max_rounds` |
| `*.brief.md` | orchestrator | `run`, `job`, `task`, `attempt`, `round`, `reviewer`, `type_file`, `provider`, `model`, `effort`, `launch`, `launch_reason`, `output`, `output_mode`, `started` |
| `work.md` | work run | `status` (`complete` or `halt`), `halt_reason`, `workspace_changes`, `finished` |
| `<reviewer>.md` | review run | `status`, `halt_reason`, `reviewer`, `focus`, `verdict`, `rejection`, `findings` (counts per severity), `finished` |
| `decision.md` | decider run | `status`, `decision`, `rejection`, `halt_reason`, `finished` |
| `record.md` | orchestrator | `task`, `status`, `attempts`, `rounds`, `carried_findings`, `runs` (§16), `finished` |
| `<name>.cli/status.json` | launcher only | §11.1 |

The `.brief.md` file is written before a run starts; the run's output file (same name
without `.brief`) is written by the run, or by the launcher for a captured run.

### 6.1 Output validity

An output file is **valid** when all of these hold:

- It is a regular file (checked with `lstat`, opened without following links). A run can
  leave a symlink at its own output path; anything but a regular file is never read.
- It starts with a frontmatter block whose `status` is `complete` or `halt`.
- `status: halt` has `halt_reason` `plan-flaw`, `blocked` or `needs-human`.
- A complete review has `verdict` `approve`, `changes` or `reject`. A complete decision has
  `decision` `revise`, `proceed`, `reject` or `halt` (`halt` also needs `halt_reason`).

Other malformation (missing counts, counts that don't add up, a missing `rejection` type)
is not a validity failure; it is the existing decider case (§14). A captured response may
have blank lines around it or one enclosing code fence, which the launcher strips; any
other text before the frontmatter makes it invalid.

## 7. Subagent types, providers, model, effort and launch

### 7.1 Types

A type is a Markdown file: frontmatter (`name`, `description`, and optionally `provider`,
`launch`, `model`, `effort`, `claude`, `codex`) and a body of standing instructions. There
are three layers:

1. **Built-in**: `harness:types/`. These are part of the harness.
2. **User**: `data:types/`.
3. **Project**: `project:types/`.

A type name resolves to the most specific layer that has it: project, then user, then
built-in. To force a layer, qualify the name: `builtin:reviewer`, `user:reviewer`,
`project:reviewer`. If none exists, the job halts with `plan-flaw`.

Built-in types: `planner`, `plan-reviewer`, `worker`, `reviewer`, `decider`. A decide run
always uses type `decider` (resolved through the layers).

Choosing providers, models and efforts for types is a human decision made when the type is
defined. The planner may set them per task or reviewer when there's a reason to, and must
keep them valid across providers (prefer provider blocks over flat values that only fit one
provider).

### 7.2 Fields and where they may appear

| Field | Values | `config.md` / `project.md` `defaults` | Type | Task (`task.md`, and its `plan.md` entry) | Reviewer entry |
|---|---|---|---|---|---|
| `provider` | `claude`, `codex`, `orchestrator`; in a type or reviewer entry also `other`, `same` | yes (work and decide runs only) | yes | yes (work run only) | yes |
| `review_provider` | `other`, `same`, `claude`, `codex` | yes | no | yes | no |
| `launch` | `auto`, `native`, `cli` | yes | yes | yes (work run only) | yes |
| `model` | a flat model (§7.4) | yes | yes | yes (work and decide runs) | yes |
| `effort` | a flat effort (§7.4) | yes | yes | yes (work and decide runs) | yes |
| `claude`, `codex` | provider block: a map with optional `model` and `effort` | yes | yes | yes (work and decide runs) | yes |

`orchestrator` means the orchestrator's provider. `other` and `same` are relative to the
provider that did the work being reviewed (§7.3). `max_rounds` may appear in a task,
`project.md` `defaults` and `config.md` `defaults`; `max_attempts` in the two `defaults`.

`resolve` reads the task's `task.md`, never `plan.md`. The two must agree; checking that is
the plan reviewer's job, and a person editing one while the job is halted edits both.

### 7.3 Provider

The provider `P` of a run is resolved first. Take the first value present in this order,
highest first; the last entry is the fallback:

| Kind | Order |
|---|---|
| `work` | task `provider`, work type `provider`, project `defaults.provider`, config `defaults.provider`, `orchestrator` |
| `decide` | `decider` type `provider`, project `defaults.provider`, config `defaults.provider`, `orchestrator` |
| `review` | reviewer entry `provider`, task `review_provider`, reviewer type `provider`, project `defaults.review_provider`, config `defaults.review_provider`, `other` |

`defaults.provider` never applies to reviews, and a task's `provider` applies to its work
run only. Then:

- `orchestrator` becomes the orchestrator's provider (`--orchestrator`).
- `same` becomes `W` and `other` becomes the provider that is not `W`, where `W` is the
  `provider` in the round's **current** `work.brief.md` (the unsuperseded one, beside the
  `reviews/` directory). That brief records what actually ran the work, so `other` stays
  correct when a work run is switched to the other provider. A work brief without a
  `provider` field (written before this change) means `claude`.
- `other` or `same` reached for a work or decide run (from a type) is an error.

The `000-plan` reviewer follows the same rules. Its `task.md` is written by the orchestrator
with no provider fields, unless the user asks at job start for a planner or plan-review
provider or launch method; then the orchestrator writes `provider`, `review_provider`,
`launch` (or a reviewer `provider`/`launch`) into `000-plan/task.md`. A person may edit it
while the job is halted.

### 7.4 Model and effort values

**Flat values** (`model`, `effort` outside a block) must say which provider they belong to:

- A flat model **belongs to `claude`** if it is `fable`, `opus`, `sonnet` or `haiku`,
  optionally followed by a bracketed suffix (`opus[1m]`), or starts with `claude-`. It
  **belongs to `codex`** if it starts with `gpt-` or `codex-`, or is `o` followed by a digit
  and anything after (`o4-mini`). `default` belongs to both. Anything else is an **error**
  naming the file and field, so a typo is never silently replaced.
- Efforts: `claude` accepts `low`, `medium`, `high`, `xhigh`, `max`. `codex` accepts
  `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra` (which of these a
  given model accepts is up to the CLI; a rejected one is a `bad-request` failure). `default`
  is valid for both. A flat effort valid for neither provider is an error.

**Provider blocks** (`claude: {model, effort}`, `codex: {model, effort}`) say it
explicitly. A block model may be any well-formed name: letters, digits and `. _ - : / [ ]`,
not starting with `-`, at most 100 characters. Unknown names are rejected by the CLI (a
`bad-request` failure). It is an error if a block model belongs to the other provider
(`codex: {model: sonnet}`), if a block effort is not `default` and not valid for that
block's provider, if a block is not a map, or if it has keys other than `model` and `effort`.

**`default`** means pass nothing:

- For a CLI run, no `--model` / `-m` or effort flag: the CLI's own default, with user config
  ignored (so not the model in the user's `~/.claude/settings.json` or `~/.codex/config.toml`;
  on this machine Claude used `claude-sonnet-5-5` and Codex `gpt-6.2-sol`).
- For a native run, no model or effort parameter: whatever a subagent gets without one. For
  Codex that is the orchestrator's own model and effort, or the user's `[agents]` defaults
  in `config.toml`; so a native `default` and a CLI `default` can differ on Codex.

An explicit `default` at a level stops the search there, like any other value.

**Validation.** `resolve` validates every provider-related field at every level in the
run's chain (§7.5), including both provider blocks and levels whose values end up unused,
and fails on the first error. A field that is not allowed at its level (§7.2), such as
`review_provider` in a type or `other` in `defaults.provider`, is also an error. Keys the
harness doesn't define are ignored, as before.

### 7.5 Model and effort precedence

For the resolved provider `P`, walk the **levels** of the run's kind, highest first:

| Kind | Levels for model, effort and blocks |
|---|---|
| `work` | task, work type, project `defaults`, config `defaults` |
| `review` | reviewer entry, reviewer type, project `defaults`, config `defaults` |
| `decide` | task, `decider` type, project `defaults`, config `defaults` |

A task's `model`, `effort` and blocks apply to its work and decide runs, not to its reviews;
a reviewer entry applies to its review only. This is how the earlier rule "the task (or the
reviewer entry within the task)" reads: work and decide runs take the task, reviews take the
reviewer entry.

- **Model**: at each level, if the level's `P` block has `model`, take it. Otherwise, if the
  level's flat `model` is present and belongs to `P` (or is `default`), take it. Otherwise
  go to the next level. If no level gives one: `sonnet` for `claude`, `default` for `codex`.
- **Effort**: at each level, if the level's `P` block has `effort`, take it. Otherwise, if
  the level's flat `effort` is present, is `default` or valid for `P`, **and** the level's
  flat `model` is absent, `default` or belongs to `P`, take it. Otherwise go to the next
  level. If no level gives one: `default`.

Model and effort are searched independently: they may come from different levels. So a
type's `model: sonnet` / `effort: high` never reaches a Codex run, and "Codex with its
default model" is just `provider: codex` (optionally `codex: {model: default}`).

### 7.6 Launch method

The `launch` value is the first present in the kind's order, else `auto`:

| Kind | Order |
|---|---|
| `work` | task, work type, project `defaults`, config `defaults` |
| `review` | reviewer entry, reviewer type, project `defaults`, config `defaults` |
| `decide` | `decider` type, project `defaults`, config `defaults` |

Then apply the first rule that matches. `launch_reason` records which one did:

| # | Condition | Launch | `launch_reason` |
|---|---|---|---|
| 1 | `P` is not the orchestrator's provider | `cli` | `provider-differs` |
| 2 | The value is `cli` | `cli` | `launch-cli` |
| 3 | `P` is `codex`, the kind is `work`, the task's `workspaces` is not empty, and the value is `auto` | `cli` | `codex-workspace` |
| 4 | The orchestrator's runtime cannot pass the resolved model natively (§7.7) | `cli` | `native-model` |
| 5 | The runtime cannot pass the resolved effort natively (§7.7) | `cli` | `native-effort` |
| 6 | Otherwise | `native` | `native` |

So an explicit `launch: native` that the runtime can't honor still resolves to `cli` (rules
4, 5), and a Codex work run with a workspace is native only by an explicit `launch: native`
at some level: the user's opt-in, which needs the orchestrator's own sandbox widened
(§9.8). Before such a launch a Codex orchestrator runs `harness-run check-sandbox
--writable <path>` for each named workspace and halts with `error` if one isn't writable.

**No fallback applies.** Task 001 found a Codex CLI work command that passes every boundary
test, so Codex CLI work runs with workspaces are supported; the plan's fallback (refusing
them) is not in effect.

### 7.7 Native capability table

A runtime can run a run natively only if its spawn tool can pass the resolved model and
effort. `resolve --orchestrator <provider>` applies this table:

| Orchestrator | Models it can pass natively | Efforts it can pass natively |
|---|---|---|
| `claude` (Claude Code) | `default`, `fable`, `opus`, `sonnet`, `haiku` (bare aliases only) | `default`, `low`, `medium`, `high`, `xhigh`, `max`; with `--no-native-effort`, only `default` |
| `codex` (Codex) | `default` | `default` |

Sources, read 2026-11-27:

- Claude Code, <https://code.claude.com/docs/en/sub-agents>: the Agent tool's per-invocation
  `model` parameter "takes a model alias, not a full model ID or `inherit`" (so full IDs and
  suffixed forms such as `opus[1m]` resolve to `cli`); a per-invocation `effort` parameter
  accepts `low`, `medium`, `high`, `xhigh`, `max` and "requires Claude Code v2.1.292 or
  later". An orchestrator whose spawn tool has no effort parameter passes
  `--no-native-effort`. **Untested:** that a spawned subagent actually runs on the
  requested model and effort.
- Codex, <https://learn.chatgpt.com/docs/agent-configuration/subagents>: model and effort
  for a spawn can only be requested in prose, or set in custom agent files and `[agents]`
  config; there is no structured per-spawn parameter. A prose request is not something the
  harness can verify, so only `default` counts. Subagents "inherit your current sandbox
  policy". **Untested:** native Codex subagents as harness runs.

**Limits.** Environment settings can override native settings without the orchestrator
knowing: Claude Code's `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` disables the per-spawn model and
`CLAUDE_CODE_EFFORT_LEVEL` overrides effort; Codex custom agent files override spawn values.
A user who relies on exact native models sets `launch: cli`.

### 7.8 Worked examples

Unless stated otherwise: `config.md` has `defaults: {model: sonnet, effort: default}` (as
the old template did); built-in types have `model: sonnet`, `effort: default`; nothing else
sets provider fields. Values are written `provider / model / effort / launch (reason)`.

1. **Existing `model: sonnet` type resolved on Codex.** Claude Code orchestrator; config adds
   `defaults.provider: codex`; task `004-x`, type `worker`, `workspaces: [api]`. Work run:
   provider: task none, type none, project none, config `codex`. Model: type `sonnet` and
   config `sonnet` belong to `claude`, skipped; fallback `default`. Effort: type and config
   `effort: default` are skipped because their level's flat model is `sonnet`; fallback
   `default`. Launch: rule 1. → `codex / default / default / cli (provider-differs)`.
2. **Claude-only setup, unchanged files.** Claude Code orchestrator; task has `model: opus`.
   Work: `orchestrator` → `claude`; model `opus` (task); effort: task has none, type has
   `default` with model `sonnet` (belongs to `claude`) → `default`; rule 6. →
   `claude / opus / default / native (native)`. Its reviewer `review` (type `reviewer`):
   provider fallback `other`, the work brief says `claude` → `codex`; model: reviewer type
   `sonnet` and config `sonnet` skipped → `default`; effort `default`; rule 1. →
   `codex / default / default / cli (provider-differs)`. This is the new default (§7.9).
   With `defaults.review_provider: same` in `config.md`, the review is
   `claude / sonnet / default / native (native)`, as before.
3. **Codex orchestrator resuming a Claude job.** The job was started from Claude Code. In
   round 1 of task `002-x`, `work.brief.md` says `provider: claude, launch: native` and
   `work.md` is valid; `reviews/review.brief.md` says `provider: codex, launch: cli`, its
   `review.cli/status.json` says `running` but no process holds the lock. A Codex
   orchestrator starts (`--orchestrator codex`). Recovery (§11.2): `status` reports the
   review `interrupted`; no earlier `review.brief.superseded-interrupted-*` exists, so it is
   superseded with cause `interrupted` and relaunched. Resolve: provider `other` relative to
   the work brief's `claude` → `codex`; model and effort `default`; codex is now the
   orchestrator's provider, the kind is review, the runtime can pass `default`/`default` →
   `codex / default / default / native (native)`. The new brief lists the superseded run.
   Round 2's work run (if any) resolves `orchestrator` → `codex`: the job continues on the
   new orchestrator's provider unless a provider is set.
4. **A review after the work run was switched.** Claude Code orchestrator; config
   `defaults.provider: codex`; task `005-x` has `workspaces: []` and reviewers `review` (no
   provider) and `security` (`provider: same`, `model: opus`). Round 2's Codex work run fails
   with `usage-limit`; it is superseded (`failed`) and the job halts. The user sets
   `defaults.provider: claude` in `project.md` and resumes. The new `work.brief.md`:
   provider `claude` (project), model `sonnet` (type), `native`. Reviews: `review` → `other`
   of `claude` → `codex / default / default / cli (provider-differs)`; `security` → `same` →
   `claude / opus / default / native (native)`. Round 1's reviews (if any) were relative to
   round 1's work brief.
5. **Codex work run with a workspace, no `launch` set.** Codex orchestrator; task `006-x`,
   `workspaces: [api]`; nothing sets provider. Work: `orchestrator` → `codex`; model:
   `sonnet` values skipped → `default`; effort `default`; rule 3. →
   `codex / default / default / cli (codex-workspace)`. Its reviewers default to `other` →
   `claude / sonnet / default / cli (provider-differs)`.
6. **The same with `launch: native`.** As 5, with `defaults.launch: native` in `project.md`.
   Rule 3 needs `auto`, so it doesn't match; the runtime can pass `default`/`default`; rule
   6. → `codex / default / default / native (native)`. Before launching, the orchestrator
   runs `check-sandbox --writable <api path>` and halts if it fails. If the worker type
   instead had `codex: {model: gpt-6.1-sol}`, rule 4 →
   `codex / gpt-6.1-sol / default / cli (native-model)`.
7. **Blocks and levels.** Claude Code orchestrator; task `provider: codex`, `model: opus`;
   type `codex: {model: gpt-6.1-sol, effort: high}`, `effort: low`. Model: task has no
   `codex` block and `opus` belongs to `claude`; type block → `gpt-6.1-sol`. Effort: task has
   none; type block → `high` (the block beats the flat `low`). →
   `codex / gpt-6.1-sol / high / cli (provider-differs)`.
8. **Effort without a model.** Task `effort: ultra`, no model. On `codex`: `ultra` is valid
   and the level has no flat model → `ultra`. On `claude`: `ultra` is not a Claude effort, so
   the level is skipped and the search continues (type `default`) → `default`.
9. **Errors.** A type with `model: sonet`: error `project:types/x.md: model: "sonet" is not
   a Claude or Codex model`, even when the run resolves to a provider block elsewhere. A task
   with `provider: other`: error (`other` is only for reviews). `codex: {model: opus}`:
   error (block model belongs to `claude`). The orchestrator halts with `error` and the
   message (§10).
10. **Claude Code without native effort.** Claude Code orchestrator on a version whose spawn
    tool has no effort parameter (`--no-native-effort`); work type sets `effort: high`. →
    `claude / sonnet / high / cli (native-effort)`.

### 7.9 Compatibility and the new review default

Files valid before this change stay valid and mean the same for a Claude-only setup
(provider `orchestrator` → `claude` from a Claude Code orchestrator, flat Claude models,
native launch, and the model levels of §7.5, which state the earlier rule per run kind),
with one exception: **reviews now run on the other provider by default**
(`review_provider: other`), including the `000-plan` plan review. A setup with only a Claude
subscription would then halt on the first review with a CLI failure. To turn it off, set
`review_provider: same` in `config.md` `defaults` (everywhere), `project.md` `defaults` (one
project), a task (one task, and so one job through its plan) or a reviewer's `provider`
(one reviewer).

## 8. Launching runs

### 8.1 The launcher

`bin/harness-run` (Python 3.9, standard library only, run as `/usr/bin/python3 -I`;
modules in `lib/harness_run/`). Both orchestrators use it. Subcommands:

| Subcommand | Purpose | Codex orchestrator |
|---|---|---|
| `resolve --job <dir> --task <id> --kind work\|review\|decide --orchestrator claude\|codex [--reviewer <name>] [--work-brief <path>] [--no-native-effort] [--data-root <path>]` | Prints `provider`, `model`, `effort`, `launch`, `launch_reason`, `type_file` as `key: value` lines; non-zero exit and one message naming file and field on error. Used for **every** run, native or CLI. Reads only. | in its sandbox |
| `start --data-root <path> [--no-path-lookup] <brief>...` | Checks each brief, creates its `<name>.cli/`, detaches a supervisor and returns once it runs. Refuses a brief whose output or `<name>.cli/` already exists. Reports each brief separately. | outside, through the user's rule (§9.7) |
| `run --data-root <path> [--no-path-lookup] <brief>` | The same supervision in the foreground, for a runtime that kills detached processes. | outside, through the user's rule |
| `wait <brief>... [--timeout SECONDS]` | Waits up to the timeout (default 90) and prints per run its state, provider, latest activity (time and summary), category, message and log path. Exit 0: all succeeded; 1: any failed or interrupted and none running; 2: any still running. Reads only. | in its sandbox |
| `status <brief>...` | The same report without waiting. Reads only. | in its sandbox |
| `check-sandbox [--writable <path>]...` | Fails, naming the path, if the launcher, its libraries, `config.md` or the Codex rules and config can be opened for writing, or a new file can be made in the harness repo, the data root top level or `~/.codex/rules`; or if a `--writable` path is not writable. Changes nothing. | in its sandbox, at every session start |
| `init [--data-root <path>]` | Creates a data root (§3) including `config.md` and `projects/AGENTS.md`; never overwrites. | run by the user in an ordinary terminal |

For `start` and `run`, `--data-root` must come right after the subcommand, exactly once; a
second one in any form (`--data-root=…` included), abbreviations and unknown options are
refused. `--no-path-lookup` disables finding a CLI on `PATH`, so only `clis` is used.

### 8.2 Launching a run, step by step

1. **Resolve** with `harness-run resolve` (`--work-brief` is the round's current
   `work.brief.md`, for reviews). On error, halt with `error` and the message; never change
   a provider or setting yourself.
2. **Write the brief** from `templates/brief.md` with the resolved values, `output_mode`
   (§8.3) and the run-specific notes, including the superseded-runs note (§11.5).
3. **Launch:**
   - **Native, Claude Code:** spawn a general-purpose subagent with the prompt (§8.4),
     passing `model` and `effort` only when they are not `default`.
   - **Native, Codex:** spawn a subagent with the prompt, requesting no model or effort.
     For a work run with workspaces, run `check-sandbox --writable` first (§7.6).
   - **CLI:** `<harness_path>/bin/harness-run start --data-root <data root> [--no-path-lookup]
     <brief>...` with absolute paths and no wrapper, pipe, redirection or environment prefix;
     a Codex orchestrator always passes `--no-path-lookup` (its rule fixes it). Then repeat
     `wait` until no run is `running`, relaying progress (§12.3) after each call. If the
     runtime kills `start`'s detached processes, use `run` instead (one brief per call).
4. **Check the result** on disk (§11).

### 8.3 Output modes

| Run | Native | CLI |
|---|---|---|
| `work` | `write` | `write` |
| `review`, `decide` | `write` | `return` |

- `write`: the run writes its own output file (the brief's `output`) last. For a CLI run
  the launcher then checks it (§6.1).
- `return`: the run has no way to write files (§9.2). Its final response is exactly the
  output file's content, frontmatter first; the launcher strips surrounding blank lines or
  one enclosing code fence, checks validity and writes it atomically to the brief's
  `output`. This is the only use of a run's response (principle 3).

The orchestrator writes `output_mode` into the brief from this table; the launcher refuses
a CLI brief whose `output_mode` disagrees with it.

### 8.4 The launch prompt

Every run, native or CLI, gets the prompt in `templates/prompt.md`: its common block, then
exactly one variant block (`write` or `return`, matching `output_mode`), joined by a blank
line, with the placeholders replaced by absolute paths. The orchestrator builds it for
native runs, the launcher for CLI runs. Both variants say that a run cannot ask the user
questions: a run that needs a person's answer halts with `status: halt`,
`halt_reason: needs-human` and its questions in the body. There is no staging clause,
because staged writes are not used (§3.1, §9.5).

## 9. Permissions

Enforcement applies to **CLI runs**. Native runs are bound by instructions only (§9.9).

### 9.1 Run kinds at a glance

| Run | Can write | Cannot write |
|---|---|---|
| CLI review, decide (both providers) | nothing in workspaces or the data root (Claude: its `work/` and `/tmp/claude-501`, §9.9) | workspaces, their git directories, the job directory, `private/`, the launcher, `config.md`, home, `~/.claude`, `~/.codex` |
| CLI work, Claude | the named workspaces and their needed git directories (minus protected files), the task's `output/`, its own output file, its `work/`, `/tmp/claude-501` | everything else, including the round directory, the brief, `.cli/`, reviews, other tasks, `job.md`, `private/`, temp |
| CLI work, Codex | the same, without temp | the same, including temp |
| Native (either) | whatever the orchestrator's session can write | per instructions only |

Review and decide runs can read everything their sandbox allows, and run `git -C <path>
diff|log|show` on both providers. Work runs have network off. Review and decide runs need
no network: the Claude review sandbox denies it (tested); Codex `read-only` is expected to
(untested).

### 9.2 Review and decide commands

- **Codex:** `codex -a never exec -s read-only --ignore-user-config --ignore-rules
  --ephemeral --skip-git-repo-check --json -c features.apps=false -C <run>/work -o
  <run>/private/response.md [-m <model>] [-c 'model_reasoning_effort="<e>"'] -` (prompt on
  stdin; `-a` goes before `exec`). Enforced by Seatbelt.
- **Claude:** from `<run>/work`: `claude -p --output-format stream-json --verbose
  --no-session-persistence --setting-sources "" --strict-mcp-config --permission-mode
  dontAsk --tools Read,Grep,Glob,Bash --allowedTools Read Grep Glob Bash --settings '<json>'
  [--model <m>] [--effort <e>]`, where the settings JSON is
  `{"sandbox":{"enabled":true,"failIfUnavailable":true,"autoAllowBashIfSandboxed":true,"allowUnsandboxedCommands":false}}`.
  - **The Claude review sandbox (D-E).** Writes are blocked by the OS-level Bash sandbox,
    not by permission patterns (Bash rules are not a boundary: `git diff --output=` writes
    files). It fails closed (invalid settings or no sandbox: the CLI refuses to start), and a
    command cannot ask to run unsandboxed. There is no Edit or Write tool. A real-CLI test
    (task 004, `tests/real/`) must show the sandbox itself blocks a workspace write that
    permissions allow, with a control.
  - A permission denial alone does not fail a run; denials are listed in the result.

### 9.3 Work commands

Writable roots, after `realpath`: the run's job files (the task's `output/` directory and
the run's output file, granted as a single file; never the round directory), each workspace
the task names (path from `project.md`; for a file workspace such as sqlite, its parent
directory) with the git directories below, and the run's `work/`.

**Git directories.** The launcher reads `.git` files, `gitdir` and `commondir` itself and
runs no `git` or other program in a workspace (repo config can execute code). For a
workspace `WS` of kind `git`:

- **Ordinary repo** (`WS/.git` is a directory `G`): writable `WS` and `G`.
- **Linked worktree** (`WS/.git` is a file naming `C/worktrees/<name>`): the link must be
  mutual (`C/worktrees/<name>/gitdir` points back to `WS/.git`), and `C` comes from its
  `commondir`. Writable: `WS`, `C/worktrees/<name>`, `C/objects`, `C/refs`, `C/logs`.
- **Protected inside those roots**, whether or not the file exists yet (an entry for a
  missing path blocks its creation): `G/hooks`, `G/config`, `G/commondir`,
  `G/config.worktree`; for every entry `<n>` of `G/worktrees/` (listed with `lstat`, no
  links followed, before each run): `G/worktrees/<n>/commondir`, `gitdir` and
  `config.worktree`. For a linked worktree: `WS/.git`, `C/hooks`, `C/config`,
  `C/worktrees/<name>/commondir`, `gitdir` and `config.worktree`. Without these entries an
  agent can redirect git to planted hooks and config (task 001).
- A kind `git` workspace without a valid `.git`, or whose link isn't mutual, is refused.

**Claude:** from `<run>/work`, the review flags with `--permission-mode acceptEdits
--permission-prompts none --tools Read,Grep,Glob,Bash,Edit,Write --allowedTools Read Grep
Glob Bash "Edit(//<path>/**)"` for each writable job directory and workspace root and
`"Edit(//<path>)"` for the output file, where `//<path>` is the absolute path written with
a leading `//` (Claude reads a single leading `/` as relative to the settings file), and settings JSON with the same `sandbox` keys plus
`"filesystem":{"allowWrite":[<writable roots>],"denyWrite":[<protected paths>]}`. Claude's
Write and Edit tools also refuse every path under `.git` as a sensitive file. The settings
JSON is built by code and passed inline (malformed JSON is taken as a file path).

**Codex:** `codex -a never exec --ignore-user-config --ignore-rules --ephemeral
--skip-git-repo-check --json -c features.apps=false -c 'default_permissions="harness"' -c
'permissions.harness.filesystem={":minimal"="read","/"="read","<run>/work"="write",
<each writable root>="write", <each protected path>="read"}' -C <run>/work -o
<run>/private/response.md [-m …] [-c …] -`, paths escaped as TOML strings. Protected paths
are `read`, not `deny` (which breaks git); `.git` needs its own `write` entry. The legacy
`-s workspace-write` with `writable_roots` must not be used: it leaves hooks and config
writable. The profile grants no temp access.

**Never** any `--dangerously-*` flag or `danger-full-access`, in any command, test or
example.

### 9.4 Isolation

CLI runs must not load the user's or a planted project's hooks, rules, plugins or MCP
servers:

- Claude: `--setting-sources "" --strict-mcp-config`. The launcher never passes
  `--mcp-config` or a `hooks` key in `--settings` (both still run under these flags).
  Bundled skills and built-in plugins still load and can't be turned off.
- Codex: `--ignore-user-config --ignore-rules` and `-c features.apps=false` (drops the
  account's app connectors; tested offline only). `work/` is never trusted, so planted
  project config and rules don't load; Codex still loads `AGENTS.md` and `.agents/skills`
  from the working directory, which is why `work/` starts empty.

### 9.5 Path swaps and the output file

The orchestrator can rename directories under `projects/` while a CLI starts, and a run can
replace its own output file with a link. Task 001 showed that neither CLI can be made to
write through a symlinked or swapped writable root or output file (Claude refuses the write;
Codex fails closed, sometimes still exiting 0). So no staging is used, and:

- the launcher resolves every path with `realpath` and refuses a job path with a symlinked
  component below the data root;
- the launcher writes only inside `<name>.cli/` and `runtime/<run-id>/`, which it creates
  fresh, through held directory descriptors with no-follow, exclusive creation and atomic
  rename, never through an existing file;
- every reader of an output file (launcher, orchestrator, reviewers) checks it with
  `lstat`, opens it without following links and treats anything but a regular file as
  missing (§6.1);
- success requires the output file, never exit 0 alone.

### 9.6 Trust anchors

The launcher's `start` and `run` may run outside the orchestrator's sandbox (§9.7). Nothing
the sandboxed session can set may decide what they trust:

- **Data root** only from `--data-root <absolute path>` (§8.1). `HARNESS_HOME` is ignored.
  A data root in a temporary directory or inside any `projects/` directory is refused.
- **Home** from the password database, not `$HOME`.
- **CLI location** from `config.md` `clis` (an executable that isn't there is an error,
  without fallback); if unset or `null`, a `PATH` lookup using only absolute entries outside
  temporary directories and the data root, unless `--no-path-lookup` is given. A CLI
  executable inside the data root's `projects/`, a temporary directory or a writable root of
  the run is refused.
- **Environment** for the CLI is built from an allow-list: `PATH` (filtered as above),
  `HOME` (from the password database), `USER`, `LOGNAME`, `LANG`, `LC_ALL`, `LC_CTYPE`,
  `TERM`, and `TMPDIR` set to the system's per-user temp directory (this exact list is
  untested; tasks 004 and 008 may adjust it, e.g. add `SHELL`, without it counting as a
  deviation, as long as no variable that selects configuration, credentials or a data root
  is added). Nothing else is inherited, in particular not `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `HARNESS_HOME` or API
  keys. A user who needs one configures a wrapper script in `clis`.
- **Brief values** go into a command only after validation (provider, model, effort and
  paths); no brief text is ever an argument.

**Refused writable roots.** After `realpath`, every writable root (workspace, derived git
directory and job path) is refused if it is or contains the home directory, or is, contains
or lies inside the launcher's repo, the data root, `~/.claude` or `~/.codex`. The only
exceptions inside the data root are the run's own job files and its own `work/` (and its
`stage/`, if staged writes were ever used; they are not, §3.1); never its
`private/`, another run's directories or a parent of these. Workspaces and git directories
are also refused if they are or lie inside a hidden directory directly under home,
`~/Library` or a temporary directory, or contain a CLI executable the launcher would run or
a `PATH` directory searched before it. A git directory inside the launcher's repo, or equal
to its git directory, is refused: there is no exemption. So a linked worktree of the running
harness checkout cannot be a CLI work run's workspace (its common git directory holds that
checkout's hooks and config); developing the harness with the harness needs a separate
clone, or native Claude work runs. Refusals name the root, the rule and what to do; they are
`refused` failures (§10.2).

### 9.7 The Codex orchestrator (D-A)

A sandboxed Codex orchestrator must not be able to edit the launcher, its libraries or
`config.md`. Requirements:

- **Start command**, run by the user from `<data root>/projects`: `codex -s workspace-write
  -a on-request -c 'sandbox_workspace_write.writable_roots=[]' --disable plugins --disable
  apps -c mcp_servers.<id>.enabled=false` (one `-c` for each `[mcp_servers.<id>]` in the
  user's Codex config) `-C <data root>/projects`. The override removes extra writable roots
  and beats a permission profile in the user config. (`-a on-request` itself is untested;
  task 007 confirms it.)
- The working directory `<data root>/projects` contains neither the harness repo nor
  `config.md`. The harness repo, the data root and `~/.codex` must not be inside a temporary
  directory (writable to the session).
- The data root, `projects/` and every directory below it, and every `runtime/*/work`, stay
  **untrusted** in Codex. A session can create `projects/<p>/.codex/` with config and rules;
  they load only if that directory is trusted.
- **Escalation:** only `start` and `run` run outside the sandbox (sandboxes don't nest and
  CLI runs need the network), through a user rules file under `~/.codex/rules/` that the user
  installs (`templates/codex-harness.rules`, task 007): `prefix_rule`s allowing exactly
  `<harness>/bin/harness-run start --data-root <data root> --no-path-lookup` and the same for
  `run`. No project-scoped rules. A Codex orchestrator therefore needs both `clis` entries in
  `config.md`. The rule also matches extra arguments after the prefix, so the launcher
  refuses a second `--data-root` and unknown options (§8.1).
- **At every session start** the Codex orchestrator confirms its working directory is
  `<data root>/projects` and runs `harness-run check-sandbox`; if either fails it changes
  nothing and tells the user how to restart.
- Tested (task 001) under this setup: the working directory and the job directories are
  writable; the launcher repo and its `.git`, `config.md`, the data root top level,
  `runtime/`, `~/.codex`, `<start dir>/.codex/` and home are not; temp is.

### 9.8 Native Codex work runs (opt-in)

A native Codex subagent inherits the orchestrator's sandbox, which cannot write workspaces.
A user who sets `launch: native` for Codex work runs with workspaces adds each workspace as
a writable directory on the orchestrator's start command (only directories that pass the
refused-roots rules, §9.6). This widens the orchestrator itself: it, and every native run,
can then write those workspaces. The orchestrator runs `check-sandbox --writable` for each
before launching (§7.6).

### 9.9 Limits

- **Native runs are bound by instructions only.** Native subagents can't be given per-spawn
  sandboxes. A Claude Code native run has the orchestrator's permissions; a Codex native run
  inherits the orchestrator's sandbox, so it can write all of `projects/` (any job) and temp.
  Native review and decide runs write their own output file. Users who need enforcement set
  `launch: cli`. With the default `review_provider: other`, every review is a CLI run.
- **Git hooks and config.** Work runs need write access to git directories to commit. The
  protected files (§9.3) close every redirect route tested, but the rest of `.git` stays
  writable (submodules' `.git/modules`, `info/`, objects, refs, worktrees the run adds
  itself). Git run later outside a sandbox in a workspace a CLI work run wrote may run code
  that run planted. The launcher runs no git in workspaces; people and the orchestrator
  should inspect `.git` before trusting it.
- **What a sandboxed Codex orchestrator can still do:** write anything under `projects/`
  (all jobs' files, `project.md`, task files, briefs, `projects/AGENTS.md`) and temp; so it
  can point a CLI work run at any directory the refused-roots rules allow, including one
  whose files the user later executes. It can make a Codex run fail by planting a link, but
  not redirect a write. It cannot reach the launcher, its libraries, `config.md` or
  `~/.codex`. `projects/AGENTS.md` is instructions, not a boundary.
- **Claude residuals:** `/tmp/claude-501` is writable by every Claude CLI run (it can't be
  closed without breaking the Bash tool); it also holds a Claude Code orchestrator's
  scratchpad and background-task files, so the orchestrator reads results only from the
  data root. The Bash tool sources `~/.zshrc`. Built-in plugins and bundled skills load.
- **Codex residuals:** commands run through `/bin/zsh -lc`. A rejected `apply_patch` or a
  tool call that cannot start shows only on stderr.
- **Claude Code orchestrator sandbox:** Seatbelt sandboxes don't nest, so `harness-run
  start` must run outside a Claude Code Bash sandbox (untested; see the README).

## 10. Halting and failure

### 10.1 When a job halts

A job halts when:

- a task is rejected (§14);
- a run (native or CLI, any kind) reports `status: halt` with a `halt_reason`, or a decision
  says `decision: halt`. Any run can do this. Halting is how a frozen plan gets changed: the
  job stops and a person decides;
- a CLI run fails (§10.2), or `resolve` or the launcher refuses a run;
- the one-rerun limit for interrupted runs is reached (§11.3);
- the orchestrator hits a situation the rules and a decider can't resolve.

The orchestrator first supersedes the run that causes the halt (§11.4), then records the
reason in `job.md` and stops:

| Field | Meaning |
|---|---|
| `halt.reason` | `blocked`, `attempts-exhausted`, `plan-flaw`, `needs-human` or `error` |
| `halt.task` | the task |
| `halt.detail` | a citation: the superseded output or `status.json` path, or the refusal message |
| `halt.provider` | CLI failures only: the provider that failed |
| `halt.category` | CLI failures only: the failure category (§10.2) |
| `halt.log` | CLI failures only: the superseded `events.jsonl` path |

A run's `halt_reason` becomes `halt.reason`. A refusal or `resolve` error has reason
`error`; a launcher refusal is a failure with category `refused` and its message.

**Several runs in one round.** When the round's reviews have all finished and more than one
failed or halted, every one of them is superseded; `halt` is filled from the first in the
task's reviewer order, and the others are named in the job log line. A failed run counts
before a halting one (`error` wins). Reviews that succeeded are kept.

**Runs that need the user.** A run cannot ask questions while it runs, and nobody can type
into a CLI run. A run that needs a person's answer writes (or returns) `status: halt`,
`halt_reason: needs-human` and its questions in the body. The orchestrator supersedes it,
halts and relays the questions with the superseded output's path. The person writes the
answers into the task's `task.md` under `## Answers` (allowed while the job is halted) and
asks the orchestrator to resume; the next brief for that step points to both (§11.5).

### 10.2 CLI failures

A CLI run fails when it doesn't succeed (§11.1). A failure is not retried and never
switches provider: after all of the round's runs have finished, the orchestrator supersedes
the failed run (cause `failed`) and halts with reason `error`, `halt.provider`,
`halt.category`, `halt.log` and `halt.detail`, and tells the user which provider failed,
why, where the log is, and that they can change the setting and resume. Categories:

| Category | Meaning |
|---|---|
| `missing-binary` | The CLI is not configured, not found or not executable |
| `not-logged-in` | Authentication failed (Claude `authentication_failed`; Codex repeated 401 errors) |
| `usage-limit` | Out of usage (Claude `rate_limit`, status 429, "You've hit your … limit"; Codex usage or rate limit messages, untested) |
| `bad-request` | The model or effort was rejected (Claude `model_not_found`, `invalid_request`; Codex `turn.failed` with an invalid request or unsupported value) |
| `refused` | The launcher refused the brief (validation, writable-root or CLI-location rules), with its message |
| `invalid-output` | The process succeeded but the output is missing, not a regular file or not valid (§6.1) |
| `launch-error` | The supervisor could not start the CLI |
| `crash` | Anything else, including unknown errors |

Claude failures are decided on `is_error` and the exit code, never `subtype`. On failure,
the launcher renames any output file to `<name>.incomplete-<YYYYMMDD-HHMM>.md`, so it is
never read as a result.

**Resuming a halted job:** a person may edit `plan.md` and `task.md` files (keeping them in
agreement), `project.md` and `config.md` settings, add or reset tasks, then ask the
orchestrator to resume; it sets `status: running` and logs what changed. Completed tasks
stay done unless the person resets them to `pending`. Because the halting run was
superseded, the step has no current brief and is launched afresh with re-resolved settings.

## 11. Starting, resuming and recovery

The orchestrator always starts a session the same way, so starting fresh and resuming are
the same thing, from either runtime. Everything is decided from files.

### 11.1 Run states

A step's current run is in one of these states:

| State | How it is known |
|---|---|
| `not-started` | The brief exists, with `launch: cli`, and there is no `<name>.cli/` |
| `running` | CLI: `harness-run status` reports it (the supervisor holds `lock`) |
| `succeeded` | CLI: `status` reports it: the process exited 0, the stream ended in the CLI's success result (Claude `result` with `is_error: false`; Codex `turn.completed`) and the output file is valid. Native: the output file is valid (§6.1) |
| `failed` | CLI: `status` reports it, with a category (§10.2) |
| `interrupted` | CLI: `<name>.cli/` exists but no process holds the lock and the run neither succeeded nor failed (including a `.cli/` with no `status.json`). Native (or a brief without `launch`, written before this change): the output file is missing, not a regular file, or has no `status` |

`status.json` (launcher only) holds at least `state` (`running`, `succeeded`, `failed`),
`run_id`, `provider`, `started`, `finished`, `exit_code`, `category`, `message`,
`activity` (`time`, `summary`) and `log`. `status` and `wait` combine it with the lock to
report `interrupted`. A valid output with `status: halt` is a succeeded run; the
orchestrator then halts on it.

A native output with a `status` that is otherwise invalid (§6.1) is handled by kind: a
review goes to the malformed-review decider case (§14); a work or decision output is
superseded with cause `failed` and the job halts with `error`, `category: invalid-output`.

### 11.2 Session start

1. Read `config.md`, `project.md` and the job's `job.md`. A Codex orchestrator also checks
   its working directory and runs `check-sandbox` (§9.7).
2. If `job.md` says `halted` and the person asks to resume: supersede, with cause `halt`,
   any current output still in place with `status: halt` or `decision: halt` (jobs halted by
   earlier harness versions), and with cause `failed` any current `failed` CLI run; then set
   `status: running`. Rejections (`verdict: reject`, `decision: reject`) are never
   superseded (§11.4); a task rejected as `blocked` or `attempts-exhausted` stays rejected
   unless the person resets it. If `job.md` says `running` but such a halting output or failed
   CLI run is found, the session died before halting: once no run of the round is running,
   supersede it and halt. (A person who sets `status: running` by hand instead of asking
   gets this case.)
3. For every current brief in the job, by state:
   - `running`: wait for it (§12.3). Never start a second copy.
   - `succeeded`: use it.
   - `failed`: once no run of the round is running, supersede it and halt (§10.2).
   - `interrupted`: apply §11.3.
   - `not-started`: start it (no superseding).
4. Make `job.md` match the files on disk (statuses, current task, attempt, round).
5. Carry on with the loop.

### 11.3 Interrupted runs and the one-rerun limit

An interrupted run is superseded with cause `interrupted` and its step is run once more with
a new, re-resolved brief that lists it (§11.5). Only files named
`<name>.brief.superseded-interrupted-*` in the step's directory count toward the limit;
`failed` and `halt` supersessions and `.incomplete-` files never do. If such a file already
exists when another interruption of the step is found, the run is superseded too and the job
halts with `error`. After the person resumes, the step is launched once more; a further
interruption halts again.

### 11.4 Superseding

To supersede a run is to rename its `<name>.brief.md`, its `<name>.cli/` (if any) and its
output file (if any) to `<name>.brief.superseded-<cause>-<time>.md`,
`<name>.cli.superseded-<cause>-<time>/` and `<name>.superseded-<cause>-<time>.md`, with one
`<time>` (`YYYYMMDD-HHMMSS`) for all three. Nothing is deleted; `.incomplete-` files keep
their names. Causes:

- `interrupted`: the run was interrupted and is rerun (§11.3).
- `failed`: a CLI run failed, or a native work or decision output was invalid.
- `halt`: the job halts because the run, native or CLI, reported `status: halt`, or because
  a decision says `decision: halt`.

**Not superseded:** rejections. Reviews with `verdict: reject` and decisions with
`decision: reject` stay in place as the round's record and follow the rejection rules
(§14), as do successful reviews in a round where another review failed or halted.

The orchestrator supersedes **before** it halts and cites the superseded path in `halt`. So
on resume there is no old result to trip over: the step has no current brief and is launched
afresh. A superseded file is never used as a result.

### 11.5 Telling the next run

Whenever the orchestrator writes a brief for a step that has superseded files, whatever the
cause, the brief lists each superseded run: its brief path, its output path if any, the
cause, and the reason: the `halt_reason` or `decision: halt` of the superseded output, or
the `category` in the superseded `status.json`, where there is one. For `needs-human` it also
points to the questions in the superseded output and to `## Answers` in the task's `task.md`.

A work run given such a list checks its workspaces and the task's `output/` for half-made
changes from those runs, finishes or undoes them, records what it found, and includes every
surviving change (also those listed in a superseded `work.md`, which it may read for this)
in its own `workspace_changes`, so a later retry can undo the whole attempt. The retry rule
for rejected attempts (§14) is unchanged.

## 12. Concurrency, long runs and progress

### 12.1 Concurrency

- One job runs at a time.
- One task runs at a time within a job.
- Within a round, all review runs execute in parallel, native and CLI mixed: the
  orchestrator starts every CLI reviewer (one `start` call may take several briefs), spawns
  every native one, and waits for all of them before reading any. Everything else is
  sequential.
- Only the orchestrator writes `job.md`, briefs and `record.md`, and renames files to
  supersede them. Only the launcher writes `<name>.cli/`, `runtime/` and captured output
  files. Runs write only their own output file, their task's `output/` and the workspaces
  their task names.

### 12.2 Long runs

CLI runs can outlast a shell's foreground timeout (Claude Code's is 10 minutes at most, 2 by
default). `start` detaches a supervisor in a new session and returns, so nothing depends on
the shell; `wait` returns within its timeout (90 seconds by default) and is called again
while anything is `running`. A runtime that kills detached processes uses `run`, which needs
a shell that can outlast the run (for example a long-running command session).

### 12.3 Progress

Each CLI streams events (Claude `stream-json`, Codex `--json`); the supervisor appends them
to `events.jsonl` as they arrive and keeps the latest activity (time and a one-line summary
of the latest tool call or message, control characters stripped, truncated) in
`status.json`. `wait` and `status` print it per run, and after **each** call the
orchestrator relays one line per running run to the user. It is display text only: the
orchestrator never follows it or decides anything from it, and it never affects success.
Codex activity can't rely on tool events alone (some tool calls show only on stderr). Native
runs show whatever progress their runtime shows. Typing into a running run is not possible;
a run that needs the user halts (§10.1).

## 13. Job lifecycle

| Status | Meaning |
|---|---|
| `running` | Being worked on (or ready to be picked up again). |
| `halted` | Stopped; needs a person. `halt` records why (§10). |
| `done` | Every task is done. |
| `abandoned` | A person decided to stop it for good. |

A job starts with only `000-plan` in `tasks/`. That task's work type is `planner` and its
reviewer is `plan-reviewer`, and it follows the same rules as any other task, including the
provider rules (§7.3). When it finishes, the orchestrator **publishes the plan**: it copies
`000-plan/output/plan.md` to the job's `plan.md` and each `000-plan/output/tasks/<id>.md` to
`tasks/<id>/task.md`. From then on the plan is frozen.

The orchestrator then runs tasks one at a time in plan order. A task is runnable when it
is `pending` and every task in its `depends_on` is `done`. When no task remains, the job
is `done`.

## 14. Task lifecycle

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

These apply once every review of the round has succeeded. A failed, halted or interrupted
review is handled first (§10, §11).

Let `R` be this round's number and `max` the task's `max_rounds` (task, then project
`defaults`, then config `defaults`, then 3). Check the rows in order and apply the first that
matches.

| # | Condition | Action |
|---|---|---|
| 1 | Any review has `verdict: reject` | Rejection (below) |
| 2 | Any critical finding and `R < max` | Next round |
| 3 | Any critical finding and `R = max` | Decider: `proceed` (carry findings forward) or `reject` |
| 4 | Any high finding and `R < max` | Decider: `revise` (next round) or `proceed` (carry forward) |
| 5 | Any high finding and `R = max` | Task done; carry the high findings forward |
| 6 | Otherwise | Task done; record medium and low findings |

If a review file is malformed (but valid, §6.1), or the rules don't clearly apply, start a
decider run and follow its `decision`.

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

## 15. Workspaces and conflicts

Two jobs that would change the same workspace in conflicting ways should be **one job**,
so its plan can order the work. For git repos, tasks may use worktrees or branches when
the plan calls for it. A general solution is deferred.

Work runs record what they changed in each workspace (`workspace_changes` in `work.md`:
commits, branches, files) so a retry or a person can undo it, including surviving changes
from superseded runs of the same step (§11.5).

## 16. Records

- **Briefs** carry `provider`, `model`, `effort`, `launch` and `launch_reason` as resolved,
  plus `output_mode`. Superseded briefs keep them, so every try is on record.
- **`<name>.cli/`** keeps the exact command, the prompt, the event log, stderr and
  `status.json` of each CLI run.
- **`record.md`** lists every run of the task under `runs`, superseded ones included, in
  the order they started: `brief` (path), `kind`, `reviewer` (review runs), `provider`,
  `model`, `effort`, `launch`, `launch_reason`, and `result`: `succeeded`, or
  `superseded-<cause>`. The orchestrator writes it from the briefs and file names, without
  judgment.

## 17. Context and learning

Runs read global and project context. **No run writes to context.** Work runs record
things worth keeping under *Learnings* in `work.md`. A later "learn" process may review job
records and update context; it is not part of the harness yet.

## 18. Deferred

- Concurrent jobs and concurrent tasks
- Generalized workspace conflict handling
- A code orchestrator (and the precise procedure it would need)
- A deterministic plan validator
- Compacting job history
- Learning and updating context from job results
- Automatic fallback between providers, and providers other than Claude and Codex
- Optional folder protections, such as an allow-list of workspace roots
