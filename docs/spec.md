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
   After approval use §20 amendments even while halted. Keep original bytes.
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
  `status`, `check-sandbox` and `init`. A Claude Code orchestrator takes a data root named
  in the user's message first (it may not be allowed to read the variable; if it can't and
  none is named, it asks). `start` and `run` take it only from `--data-root`
  (§9.6). It must not be inside a temporary directory or inside any directory named
  `projects` (the directory-name restriction is standalone only).
- **Vendored setup** ([guide](vendoring.md)): a trusted application checkout may contain
  both the harness at `workhorse/` and its sibling data root at `harness/` only for a
  Claude Code orchestrator using exclusively native Claude runs. The checkout itself
  is the single Git workspace `repo` of every named project. In this mode only,
  `vendored: true` and `harness_path: ../workhorse` in config and workspace `path: ".."`
  in project.md are required. Both paths are relative to the data root. Use absolute
  paths derived from the current checkout in commands and prompts. The vendored
  launcher and data root must be siblings in the same physical checkout.
  `workhorse/VENDORED` identifies the runtime. `workhorse/VERSION` holds the upstream commit. Store `workhorse@<first seven hex characters>`
  in job.md, appending `-modified` for changes under workhorse/ only.
  `resolve` rejects mismatched layouts and all results except native Claude. Halt
  with `error` on refusal. Vendored launchers refuse `start` and `run`, and standalone
  launchers refuse CLI launches against a vendored config. Native runs share session
  permissions. All CLI and Codex restrictions remain in force (§9.9).
  Record the branch and the committed workhorse tree ID in job.md. The
  orchestrator checks Git state and checkpoints at creation, each completed step,
  round and task, after halt renames and on completion. During long runs attempt
  a save every 30 minutes at a quiet point (orchestrator.md §2, §7). The owner
  selects push (default, approved origin branch only), local commit or manual
  in HARNESS.md. Checkpoint exit 4 means the eligible files were saved but
  the listed changes remain local. Permit recovery under orchestrator.md §2.
  Before recording task success in push or local mode, checkpoint while the
  task is running. Log unsaved application paths or missing deliverables and
  checkpoint the warning. Require recovery and verification before marking
  the task done, even in a fresh checkout (orchestrator.md §6 and §8).
  Recovery is the task's next round, with its usual reviews. At the round limit,
  or when ownership of the paths is unclear, halt with `error`. Changes the owner
  confirms as theirs don't block completion.
  Other nonzero exits stop new launches pending recovery.
- **Config**: `<data root>/config.md`. Its frontmatter records where the harness repo is,
  where the CLIs are, which directories may hold workspaces (`allowed_workspace_roots`,
  §9.6) and defaults (see `templates/config.md`). `harness_path`, `clis` and
  `allowed_workspace_roots` are top-level keys, read only from `config.md`, never from
  `project.md`, a type, a task or a brief.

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
              attempts.reset-<time>/, output.reset-<time>/, record.reset-<time>.md   (after a reset, §10.2)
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

A third sibling name, `stage/`, is reserved for staged writes. The CLI probe showed they are not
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
| `response.md` | The final response as the CLI gave it, before any stripping (Claude: `result.result`; Codex: the `-o` file, else its last agent message); written when the CLI ends, for every mode |
| `status.json` | State and result, written atomically (§11.1) |
| `lock` | Held by the supervisor while it or its CLI process lives (§8.5) |

A `.cli/` that `start` created for a refused brief holds only `status.json` (§8.1); the
missing files are expected there, not a sign of corruption. The launcher's temporary files
(`.status.json.tmp-*`, `.output.md.tmp-*`) live only here and only for an instant; one left
behind by a killed supervisor means nothing. Native runs have no `.cli/` directory.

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
- **Incomplete names**: `<name>.incomplete-<YYYYMMDD-HHMMSS>.md`, used by the launcher for an
  output file of a failed CLI run; earlier harness versions used `<name>.incomplete-<YYYYMMDD-HHMM>.md`
  for partial output. Such files keep their names; they are never results and never count
  toward any limit.
- **Reset names**: `attempts.reset-<time>/`, `output.reset-<time>/` and
  `record.reset-<time>.md` in a task directory, `<time>` as above (§10.2). Nothing under
  them is ever a result or counted.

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
YAML frontmatter**. The orchestrator may inspect the body to verify finding
headings, counts, flag explanations and the presence of required rulings (§14),
cite evidence or relay questions. Leave semantic judgments to runs. The templates in `templates/` are
canonical; this section summarizes them. Every field added for providers is optional, so
files written before it stay valid (§7.9).

| File | Written by | Key frontmatter |
|---|---|---|
| `config.md` | user (`harness-run init` creates it) | `vendored` (only in vendored mode), `harness_path`, `clis` (`claude`, `codex`: absolute path or `null`), `allowed_workspace_roots` (list of absolute directory paths; unset or empty allows none, §9.6), `defaults`: `provider`, `review_provider`, `launch`, `model`, `effort`, `claude`, `codex`, `max_rounds`, `max_attempts` |
| `project.md` | user / orchestrator at setup | `name`, `description`, `workspaces` (name, path, kind, notes), `defaults` (same keys as `config.md` `defaults`) |
| type files | person | `review_rules_version`, `name`, `description`, `provider`, `launch`, `model`, `effort`, `claude`, `codex` |
| `job.md` | orchestrator only | `id`, `project`, `title`, `status`, `harness_version`, optional boolean `plan_imported`, `branch` and `harness_tree` (vendored only), `created`, `updated`, `current_task`, `halt` (`reason`, `task`, `detail`, `superseded`, and for failures `provider`, `category`, `log`), `tasks` |
| `request.md` | orchestrator (verbatim from user) | `job`, `received` |
| `plan.md` | planner run | `job`, `tasks` (the DAG: `id`, `title`, `type`, `depends_on`, `reviewers`, and optional `provider`, `review_provider`, `launch`, `model`, `effort`, `claude`, `codex`, `max_rounds`) |
| `task.md` | planner run (orchestrator for `000-plan`) | `id`, `title`, `type`, `depends_on`, `inputs`, `outputs`, `workspaces`, `reviewers` (each: `name`, `type`, `focus`, optional `provider`, `launch`, `model`, `effort`, `claude`, `codex`), optional `provider`, `review_provider`, `launch`, `model`, `effort`, `claude`, `codex`, `max_rounds` |
| `*.brief.md` | orchestrator | `run`, `job`, `task`, `attempt`, `round`, `reviewer`, `type_file`, `provider`, `model`, `effort`, `launch`, `launch_reason`, `output`, `output_mode`, `started` |
| `work.md` | work run | `status` (`complete` or `halt`), `halt_reason`, `workspace_changes`, `finished` |
| `<reviewer>.md` | review run | `status`, `halt_reason`, `reviewer`, `focus`, `verdict`, `rejection`, `findings` (counts per severity), optional `non_repairable`, `finished` |
| `decision.md` | decider run | `status`, `decision`, `rejection`, `halt_reason`, `rulings`, `recurrence` as applicable, optional `dismissed_findings`, `finished` |
| `record.md` | orchestrator | `task`, `status`, `attempts`, `rounds`, `carried_findings`, `runs` (§16), `finished` |
| `timing.json` | orchestrator via timing only | §13 |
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

A type is a Markdown file: frontmatter (`review_rules_version`, `name`, `description`, and optionally `provider`,
`launch`, `model`, `effort`, `claude`, `codex`) and a body of standing instructions. There
are three layers:

1. **Built-in**: `harness:types/`. These are part of the harness.
2. **User**: `data:types/`.
3. **Project**: `project:types/`.

Every selected type must declare integer `review_rules_version: 4`, including
user and project overrides. Resolve refuses missing or stale versions. Before
attesting compatibility, update instructions against §14. Migrate vendored
model-only overrides to role_models. Do not rewrite prior briefs or records.

A type name resolves to the most specific layer that has it: project, then user, then
built-in. To force a layer, qualify the name: `builtin:reviewer`, `user:reviewer`,
`project:reviewer`. If none exists, `resolve` fails and the job halts with `error`, like any
`resolve` error (§8.2).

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
- `other` or `same` **selected** for a work or decide run (from a type) is an error. In a
  type they are valid (§7.2) and are not an error while a higher level supplies the value.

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
  ignored (so not the model in the user's `~/.claude/settings.json` or `~/.codex/config.toml`).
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

In vendored projects the optional `role_models` map in project.md supplies a
replacement flat model at the type level by unqualified type name. Values must
be native Claude aliases (§7.7). Task and reviewer overrides still win, as do
provider-specific blocks at the same level.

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
4, 5), and a Codex work run with a workspace is native only when the first `launch` value
present in its order is `native` (a higher `auto` or `cli` wins over a lower `native`): the
user's opt-in, which needs the orchestrator's own sandbox widened (§9.8). Before writing
such a run's brief, a Codex orchestrator applies the checks of §9.8: no named workspace may
be kind `git`, and each must pass `harness-run check-sandbox --writable` (writable, and
inside `allowed_workspace_roots`). Otherwise it
writes no brief and halts with `error` (§8.2). `resolve` doesn't make these checks.

**No fallback applies.** The CLI probe found a Codex CLI work command that passes every
boundary test, so Codex CLI work runs with workspaces are supported; the plan's fallback
(refusing them) is not in effect.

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
  suffixed forms such as `opus[1m]` resolve to `cli`). The page gives `low`, `medium`,
  `high`, `xhigh`, `max` as the values of a subagent's frontmatter `effort` field and says a
  per-invocation `effort` parameter "requires Claude Code v2.1.292 or later"; that the
  per-invocation parameter takes the same values is assumed (**untested**; the part of the
  page read does not list them). An orchestrator whose spawn tool has no effort parameter passes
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
   orchestrator starts (`--orchestrator codex`); the Claude Code session was closed first
   (§11). Recovery (§11.2): `status` reports the
   review `interrupted`; no earlier `review.brief.superseded-interrupted-*` exists, so it is
   superseded with cause `interrupted` and relaunched. Resolve: provider `other` relative to
   the work brief's `claude` → `codex`; model and effort `default`; codex is now the
   orchestrator's provider, the kind is review, the runtime can pass `default`/`default` →
   `codex / default / default / native (native)`. The new brief lists the superseded run.
   This rerun is native and so not sandboxed (§9.9); `launch: cli` would make it CLI.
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
   6. → `codex / default / default / native (native)`. Before writing the brief, the
   orchestrator applies §9.8: if `api` is kind `git` it halts with `error`; if it is kind
   `folder` it runs `check-sandbox --writable <api path>` and halts if that fails. If the
   worker type instead had `codex: {model: gpt-6.1-sol}`, rule 4 →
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

Except for the type migration in §7.1, files valid before the provider change stay valid and mean the same for a Claude-only setup
(provider `orchestrator` → `claude` from a Claude Code orchestrator, flat Claude models,
native launch, and the model levels of §7.5, which state the earlier rule per run kind),
with one exception: **reviews now run on the other provider by default**
(`review_provider: other`), including the `000-plan` plan review. A setup with only a Claude
subscription would then halt on the first review with a CLI failure. To turn it off, set
`review_provider: same` in `config.md` `defaults` (everywhere), `project.md` `defaults` (one
project), a task (one task, and so one job through its plan) or a reviewer's `provider`
(one reviewer).

**CLI work runs need `allowed_workspace_roots`.** A `config.md` without it stays valid, but
every CLI work run with workspaces, and every native Codex opt-in check, is refused until the
user lists the directories (§9.6). Runs without workspaces, review and decide runs, native
Claude runs and `resolve` don't read it.

Smaller differences for files that were valid but unusual, or for habits:

- **Full model IDs and suffixed aliases** (`model: claude-opus-5-5`, `opus[1m]`), which the
  old spec discouraged, now resolve to `cli` (`native-model`, §7.7): the run gets CLI
  permissions (for a work run: network off, restricted writable roots, possibly a refusal).
  To keep native launch, use a bare alias (`opus`).
- **An effort on a runtime without a native effort parameter** (`--no-native-effort`) now
  resolves to `cli` (`native-effort`). To keep native launch, remove the effort or set it to
  `default`.
- **Resuming.** A person used to set `status: running` in `job.md`; now they ask the
  orchestrator to resume (§10.2). Setting it by hand still works and is treated as a resume
  request (§11.2 step 3). A job halted by an earlier harness version left its halting output
  in place; the resume supersedes it first.
- **An invalid output** (§6.1), for example a review with `verdict: maybe`, halts the job
  with `invalid-output` whether the run was native or CLI; it no longer goes to a decider.
  Malformed but valid reviews still do (§14).

## 8. Launching runs

### 8.1 The launcher

`bin/harness-run` (Python 3.9, standard library only; modules in `lib/harness_run/`). Both
orchestrators use it. `start` and `run` are always invoked as
`<python3> -I <harness_path>/bin/harness-run …`, where `<python3>` is the absolute path of
the **real** interpreter, never `/usr/bin/python3`, `/usr/bin/env` or another `xcrun` shim
(§9.7, §9.9). The file's `#!/usr/bin/python3 -I` line is for the other subcommands and
interactive use. Subcommands:

| Subcommand | Purpose | Codex orchestrator |
|---|---|---|
| `timing --data-root ROOT --job DIR EVENT [flags]` | Record or inspect runner observations (§13). | in its sandbox |
| `audit --job <dir>` | Read-only consistency report (§16). | in its sandbox |
| `review-route --job DIR --task ID --round R --max-rounds MAX [flags]` | Read current reviews and decision to apply §14. | in its sandbox |
| `resolve --job <dir> --task <id> --kind work\|review\|decide --orchestrator claude\|codex [--reviewer <name>] [--work-brief <path>] [--no-native-effort] [--data-root <path>]` | Prints `provider`, `model`, `effort`, `launch`, `launch_reason`, `type_file` as `key: value` lines; non-zero exit and one message naming file and field on error. Used for **every** run, native or CLI. Reads only. | in its sandbox |
| `start --data-root <path> [--no-path-lookup] <brief>...` | Checks each brief, creates its `<name>.cli/`, detaches a supervisor and returns once it runs. Reports each brief separately as `started`, `exists`, `refused` or `failed` (below, §8.5). | outside, through the user's rule (§9.7) |
| `run --data-root <path> [--no-path-lookup] <brief>` | The same supervision in the foreground, for a runtime that kills detached processes. | outside, through the user's rule |
| `wait <brief>... [--timeout SECONDS]` | Waits up to the timeout (default 90) and prints per run its state, provider, latest activity (time and summary), category, message and log path. Exit 0: all succeeded; 1: any failed, interrupted, not started or an anomaly, and none running; 2: any still running; 3: nothing reported (§8.5). Reads only. | in its sandbox |
| `status <brief>...` | The same report without waiting. Reads only. | in its sandbox |
| `check-sandbox [--data-root <path>] [--writable <path>]...` | Fails, naming the path, if the data root, its `config.md` or `bin/harness-run` is missing; if the launcher, its libraries, `config.md`, the harness repo's git config and pointer files or the Codex rules and config can be opened for writing; if a new file can be made in the harness repo, its git directories or their `hooks/`, the data root top level, `~/.codex` or `~/.codex/rules`; or if a `--writable` path is not writable or, after `realpath`, not inside a directory listed in `config.md` `allowed_workspace_roots` (§9.6; the list is read only when `--writable` is given). Changes no existing file; where it can create files (the failing case), it creates probe files and removes them at once. Prints a note, without failing, when the session can write the `xcrun` cache (§9.9): temp is writable to a Codex orchestrator by design, so the note only reminds that `start` and `run` must never be escalated through a shim. | in its sandbox, at every session start |
| `checkpoint --job <dir> --branch <branch> [--push]` | Vendored only. Require the branch recorded in job.md and the policy in HARNESS.md. Commit the selected jobs and project evidence per §20.6. Refuse embedded Git repos. Report outside changes and ignored state with exit 4 after saving. With explicit authorization, publish the pinned commit to the same non-default branch on origin and verify its ref. Refuse an unknown remote HEAD. | Claude orchestrator (§3) |
| `init [--data-root <path>]` | Creates a data root (§3) including `config.md` and `projects/AGENTS.md`; never overwrites. | run by the user in an ordinary terminal |

For `start` and `run`, `--data-root` must come right after the subcommand, exactly once; a
second one in any form (`--data-root=…` included), abbreviations and unknown options are
refused. `--no-path-lookup` disables finding a CLI on `PATH`, so only `clis` is used.

Per brief, `start` (and `run`) has four outcomes, printed one line per brief in the order
given (`<outcome>: <brief>[: <message>]`):

- `started`: `<name>.cli/` was created and the supervisor runs.
- `exists`: the brief's output file or `<name>.cli/` already exists. `start` writes nothing
  for that brief. This is not a failure of the run: someone already started or finished it.
  The orchestrator classifies the brief again with `status` (§11.1) and never supersedes it
  on this outcome alone.
- `refused`: any other check failed (validation, `output_mode`, writable-root or CLI-location
  rules, a missing or unusable CLI). `start` creates `<name>.cli/` with only `status.json`
  (`state: failed`, `category: refused` or `missing-binary`, the message, `log: null`), so
  the refusal is on disk and the brief is `failed`, never `not-started`. If even that can't
  be written, `start` says so and the orchestrator records the message in `halt.detail`.
  A brief whose own path fails the checks (not below the data root, not at a brief's
  place, a symlinked directory, no such file) gets nothing written, because the launcher
  never creates a directory where such a path points: its line says `not recorded`.
- `failed`: the checks passed and `<name>.cli/` was made, but the CLI could not be started
  (`status.json`: `state: failed`, category `launch-error`, or `missing-binary` if the CLI
  vanished). Treated like `refused`.

The `.cli/` directory is the marker that a CLI run was attempted: a brief with `launch: cli`
and no `.cli/` never ran. The details of `start`, `run`, `status` and `wait` are in §8.5.

### 8.2 Launching a run, step by step

Runs are launched in **groups**: the work run alone, the review runs being launched
together (all of the round's reviewers, or those being rerun), or the decision alone.

1. **Resolve** every run of the group with `harness-run resolve` (`--work-brief` is the
   round's current `work.brief.md`, for reviews). For a native Codex work run with
   workspaces, also apply the checks of §9.8. If a run resolved to `native` and the
   orchestrator has no way to spawn a fresh subagent, that is a pre-launch error too (the
   user sets `launch: cli`). All of this happens **before any brief of the group is
   written**. On any error, write no brief and halt with `error` and the message
   (`halt.detail`); never change a provider or setting yourself.
2. **Write the briefs** from `templates/brief.md` with the resolved values, `output_mode`
   (§8.3) and the run-specific notes, including the superseded-runs note (§11.5). A task's
   first brief is written only after the task is `running` in `job.md` (§13).
3. **Launch:**
   - **Native, Claude Code:** spawn a general-purpose subagent with the prompt (§8.4),
     passing `model` and `effort` only when they are not `default`.
   - **Native, Codex:** spawn a subagent with the prompt, requesting no model or effort.
   - **CLI:** `<python3> -I <harness_path>/bin/harness-run start --data-root <data root>
     [--no-path-lookup] <brief>...` (`<python3>` as in §8.1) with absolute paths and no
     wrapper, pipe, redirection or environment prefix;
     a Codex orchestrator always passes `--no-path-lookup` (its rule fixes it). Then repeat
     `wait` until no run is `running`, relaying progress (§12.3) after each call. If the
     runtime kills `start`'s detached processes, use `run` instead (one brief per call).
     A `refused` brief is a `failed` run (§8.1); an `exists` brief is classified again.
4. **Check the results** on disk (§11.1) once **no run of the group is running**. The
   orchestrator never halts while a run of the round is still running: it waits for the
   others first (§10.1), whatever caused the halt.

A brief that was written but whose run never started is handled from files: a CLI brief
refused by `start` has a `.cli/` with `state: failed` and is superseded with cause `failed`,
never `interrupted`. A CLI brief with no `.cli/` and no output file is `not-started` and is
started. A native
brief has no such marker: if the session dies between writing it and spawning the run, it
reads as `interrupted` on resume and counts toward the one-rerun limit (§11.3). That is the
one case where a run that never started counts as an interruption.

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

### 8.5 `start`, `run`, `status` and `wait` in detail

**Exit codes.**

| Subcommand | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `start` | every brief `started` or `exists` | any brief `refused` or `failed` | (not used) | nothing was done: bad command line (including every `--data-root` refusal by `parse_launch_args`) or an internal error |
| `run` | the run succeeded | it failed, was interrupted, refused, or the brief was not recorded | `exists`, and that run is still running elsewhere | as for `start` |
| `wait`, `status` | every run `succeeded` | any run not `succeeded` (and none `running`) | any run `running` | nothing was reported: bad command line or an internal error |

`wait` and `status` never return 1 or 2 for a usage error, so an orchestrator looping on
exit code 2 cannot loop on a typo.

**Report format.** `status`, `wait` and `run` (after its outcome line) print one block per
brief, blocks separated by a blank line, each line `key: value` on one line (control
characters removed, long values truncated, `null` when empty):

```
run: <brief path>
state: running | succeeded | failed | interrupted | not-started | anomaly
provider: claude | codex | null
activity: <YYYY-MM-DDTHH:MM:SS> <summary> | null
category: <failure category, §10.2> | null
message: <one line> | null
log: <the .cli/events.jsonl path> | null
```

`not-started` (no `.cli/`, no output) and `anomaly` (an output but no `.cli/`, or a `.cli`
that is not a directory: §11.1, anomalies) count as not succeeded and are never waited for.

**What `start` does, per brief, in this order:** check the brief's path and open its
directory without following links (else `refused`, not recorded); `exists` if the output
or `<name>.cli/` is there; check everything (`refused` on any refusal, recorded); create
`<name>.cli/` fresh (`mkdir`, so two `start`s of one brief cannot both proceed) and hold its
descriptor; create `lock` and take it; write `status.json` (`running`), `command.txt`,
`prompt.md`, and create `events.jsonl` and `stderr.log`; create the run directories (§3.1)
and run the final swap check (task 004); then fork the supervisor. The supervisor calls
`setsid`, forks again, puts its standard streams on `/dev/null` (so the calling shell sees
`start` end), closes every other inherited descriptor, starts the CLI and tells `start`
through a pipe. `start` prints `started` only once the CLI process exists (after 30 s
without word it prints `started` with a note to check `status`). The detached supervisor is
a fork of `start`, so it uses exactly the `--data-root`, checks and command that `start`
made; nothing is re-read or re-checked by path. `run` does the same, without forking, and
prints the report at the end.

**The supervisor.**

- The CLI runs in a new session and process group, from `work/`, with the environment and
  argv of §9.2-§9.6, stdin the prompt (through a pipe), stdout read by the supervisor and
  stderr written straight to `stderr.log`. It inherits no descriptor of the launcher but its
  own hold on the lock.
- stdout is appended to `events.jsonl` as it arrives and read line by line (§12.3).
  Malformed lines, events of unknown shape and lines over 8 MiB are logged and ignored; a
  final result too large to read fails the run (`crash`). `events.jsonl` stops growing at
  1 GiB.
- `activity` in `status.json` is rewritten at most twice a second while it changes.
- When the CLI exits, the supervisor sends `SIGTERM` to what is left of its process group,
  then `SIGKILL` after 2 seconds, then decides the result (below), writes the final
  `status.json`, and only then lets go of the lock. A `SIGTERM` to the supervisor (or
  `SIGINT`/`SIGHUP` to a foreground `run`) is passed to the CLI's group, and the run fails
  as `crash`.
- **Liveness.** `lock` is held with `flock(LOCK_SH)` through two separate open file
  descriptions: the supervisor's, and one the CLI process inherits. So it is held while the
  supervisor or the CLI (or any process the CLI started that still has it) lives, a killed
  supervisor does not make a running CLI look interrupted, and the CLI cannot release the
  supervisor's hold. Readers test it with `LOCK_EX | LOCK_NB` on a read-only descriptor
  (this works inside a Codex read-only sandbox; tested). PIDs in `status.json` are for
  people and tests, never for liveness.
- **Deciding the result.** Success needs all three: exit 0; the stream's last event is the
  CLI's success result (Claude `result` with `is_error: false`; Codex `turn.completed`,
  with no `turn.failed` after it); and a valid output (§6.1). For `return` mode the
  response is stripped (§6.1), checked, written to a temporary file in `.cli/` and linked
  into place under the output's name, which fails if anything (a planted link included) is
  there; the temporary name is then removed. For `write` mode the run's output file is
  checked with `lstat` and read without following links. Exit 0 with no success result is
  `crash` ("the stream did not end in the CLI's success result"); a successful process and
  stream with a missing or invalid output is `invalid-output`; otherwise the category comes
  from §10.2. On failure, whatever is at the output path (file, link or directory) is
  renamed to `<name>.incomplete-<YYYYMMDD-HHMMSS>.md`, never replacing anything (a taken
  name gets `-2`, `-3`, …), and the message names it. Nothing else is ever done to a run's
  output: `finished` goes only into `status.json`.
- **Writing.** Every file the launcher writes is in `<name>.cli/`, `runtime/<run-id>/` or
  the captured output, written relative to held descriptors with `O_CREAT | O_EXCL |
  O_NOFOLLOW`. `status.json` is replaced by writing a fresh temporary file and renaming it
  over the old name, which replaces a planted symlink or hard link as an entry and never
  writes through it. The orchestrator renaming `<name>.cli/` while a run is live does not
  redirect any write (tested with links planted at every name the launcher writes).

## 9. Permissions

Enforcement applies to **CLI runs**. Native runs are bound by instructions only (§9.9).

### 9.1 Run kinds at a glance

| Run | Can write | Cannot write |
|---|---|---|
| CLI review, decide (both providers) | nothing in workspaces or the data root but its own `work/` (Claude only; also `/tmp/claude-<uid>`, §9.9) | workspaces, their git directories, the job directory, `private/`, the launcher, `config.md`, home, `~/.claude`, `~/.codex` |
| CLI work, Claude | the named workspaces and their needed git directories (minus protected files), the task's `output/`, its own output file, its `work/`, `/tmp/claude-<uid>` | everything else, including the round directory, the brief, `.cli/`, reviews, other tasks, `job.md`, `private/`, temp |
| CLI work, Codex | the same, without temp | the same, including temp |
| Native (either) | whatever the orchestrator's session can write | per instructions only |

Review and decide runs can read everything their sandbox allows, and run `git -C <path>
diff|log|show` on both providers. Work runs have network off. Review and decide runs need
no network: both sandboxes deny it to shell commands (Claude: a real review run; Codex:
`read-only` under `codex sandbox`; task 008).

### 9.2 Review and decide commands

- **Codex:** `codex -a never exec -s read-only --ignore-user-config --ignore-rules
  --ephemeral --skip-git-repo-check --json -c features.apps=false -c features.hooks=false
  -c 'web_search="disabled"' -c features.image_generation=false
  -c features.plugins=false -C <run>/work -o <run>/private/response.md [-m <model>] [-c 'model_reasoning_effort="<e>"'] -` (prompt on
  stdin; `-a` goes before `exec`). Enforced by Seatbelt.
- **Claude:** from `<run>/work`: `claude -p --output-format stream-json --verbose
  --no-session-persistence --setting-sources "" --strict-mcp-config --permission-mode
  dontAsk --tools Read,Grep,Glob,Bash --allowedTools Read Grep Glob Bash --settings '<json>'
  [--model <m>] [--effort <e>]`, where the settings JSON is
  `{"sandbox":{"enabled":true,"failIfUnavailable":true,"autoAllowBashIfSandboxed":true,"allowUnsandboxedCommands":false,"filesystem":{"denyWrite":[<denied paths>]}}}`.
  - **Denied paths (every Claude run, work runs included).** A deny beats every grant
    (tested), so these stay closed even if the run's temp grant is redirected (§9.9):
    the launcher's repos and git directories (§9.6); `config.md`, the links on the way to
    it and its target; `~/.claude`, `~/.codex`, `~/Library`; under home `.claude.json`,
    `.zshenv`, `.zprofile`, `.zshrc`, `.zlogin`, `.zlogout`, `.bash_profile`,
    `.bash_login`, `.bashrc`, `.profile`, `.gitconfig`, `.config`, `.ssh`, `.local`; in the
    data root `config.md`, `context/`, `types/`, `projects/`, `claude-orchestrator.json`;
    the run's `private/`; and the files and install trees of the configured or found CLIs
    and of the launcher's Python (§9.6). Each is listed as written and `realpath`-ed,
    whether or not it exists. A path that is, contains or lies inside one of the run's own
    writable roots is left out (so a work run, which writes job files, doesn't deny
    `projects/`). Workspaces can't lie in a hidden directory under home or in `~/Library`
    (§9.6), so an entry under home is left out this way only if the data root is inside it,
    or if it is a link whose target overlaps one of the run's writable roots (for example
    `~/.zshrc` linked into a dotfiles repo that is a workspace; the run may then write the
    target, and the link itself stays denied).
    A denied path containing `*`, `?`, `[`, `]`, `{` or `}` refuses the run.
  - **Denied paths that are never left out (every Claude run).** `.git` in the run's
    directory `runtime/<run-id>/`, in `runtime/`, in the data root and in every directory
    above it up to `/`, along both the path as written and its `realpath`; `.git` in home;
    and `.git` and `.codex` in the data root's `projects/`. Each is also `realpath`-ed. If
    one is, contains or lies inside a writable root of the run, the run is refused. This
    keeps a run whose temp grant is redirected from making a later run's directory, or the
    orchestrator's start directory, part of a git work tree (§9.9). The run's own `work/`
    is below all of these and is not covered.
  - **The Claude review sandbox (D-E).** Writes are blocked by the OS-level Bash sandbox,
    not by permission patterns (Bash rules are not a boundary: `git diff --output=` writes
    files). It fails closed (invalid settings or no sandbox: the CLI refuses to start), and a
    command cannot ask to run unsandboxed. There is no Edit or Write tool. A real-CLI test
    (in the launcher's `tests/real/`) must show the sandbox itself blocks a workspace write that
    permissions allow, with a control.
  - A permission denial alone does not fail a run; denials are listed in the result.

### 9.3 Work commands

Writable roots, after `realpath`: the run's job files (the task's `output/` directory and
the run's output file, granted as a single file; never the round directory), each workspace
the task names (path from `project.md`; for a file workspace such as sqlite, its parent
directory) with the git directories below, and the run's `work/`. Each workspace
directory and git directory granted must also pass the allow-list of §9.6.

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
  agent can redirect git to planted hooks and config (tested in the CLI probe).
- A kind `git` workspace without a valid `.git`, or whose link isn't mutual, is refused.

**Claude:** from `<run>/work`, the review flags with `--permission-mode acceptEdits
--permission-prompts none --tools Read,Grep,Glob,Bash,Edit,Write --allowedTools Read Grep
Glob Bash "Edit(//<path>/**)"` for each writable job directory and workspace root and
`"Edit(//<path>)"` for the output file, where `//<path>` is the absolute path written with
a leading `//` (Claude reads a single leading `/` as relative to the settings file), and settings JSON with the same `sandbox` keys plus
`"filesystem":{"allowWrite":[<writable roots>],"denyWrite":[<protected paths>, <denied
paths of §9.2>]}`. Claude's
Write and Edit tools also refuse every path under `.git` as a sensitive file. The settings
JSON is built by code and passed inline (malformed JSON is taken as a file path).

**Codex:** `codex -a never exec --ignore-user-config --ignore-rules --ephemeral
--skip-git-repo-check --json -c features.apps=false -c features.hooks=false -c
'web_search="disabled"' -c features.image_generation=false -c
features.plugins=false -c 'default_permissions="harness"' -c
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
- Codex: `--ignore-user-config --ignore-rules`, `-c features.apps=false` (drops the
  account's app connectors; offline check in the CLI probe, accepted without warning by
  real `exec` runs in task 004) and `-c features.hooks=false` (Codex's `hooks` feature is
  stable and on by default; this turns it off as well, so no hook file Codex might find
  runs; added in task 004, not probed separately). `work/` is never trusted, so planted
  project config and rules don't load; Codex still loads `AGENTS.md` and `.agents/skills`
  from the working directory, which is why `work/` starts empty.
- Codex also gets `-c 'web_search="disabled"'` and `-c features.image_generation=false`.
  Both tools are carried out by the model service, so the sandbox's network rules don't
  apply to them: without these settings a real `exec` run with `--ignore-user-config` listed
  `web__run` and `image_gen__imagegen` among its tools, and with them runs listed neither
  (task 008; the models' own tool lists).
- And `-c features.plugins=false`: without it a run still listed plugin skills (`pages:*`,
  `sites:*`, `visualize:*`, `work-pets:*`, `plugin-management`), with it none (task 008).
  The built-in skills (`imagegen`, `openai-docs`, `skill-creator`, `skill-installer`) and
  the sub-agent (`collaboration.*`) tools still appear; what a sub-agent may do was not
  tested.

### 9.5 Path swaps and the output file

The orchestrator can rename directories under `projects/` while a CLI starts, and a run can
replace its own output file with a link. The CLI probe showed that neither CLI can be made to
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
  the run is refused. The CLI path itself may hold any characters (it is only `argv[0]`).
- **Environment** for the CLI is built from an allow-list: `PATH` (filtered as above),
  `HOME` (from the password database), `USER`, `LOGNAME`, `LANG`, `LC_ALL`, `LC_CTYPE`,
  `TERM`, and `TMPDIR` set to the system's per-user temp directory (this exact list is
  untested; the launcher may add a variable a CLI needs to run, such as `SHELL`, but never
  one that selects configuration, credentials or a data root). Nothing else is inherited, in particular not `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `HARNESS_HOME`,
  `DEVELOPER_DIR`, `SDKROOT`, `TOOLCHAINS` or API keys. A user who needs one configures a wrapper script in `clis`.
- **Brief values** go into a command only after validation (provider, model, effort and
  paths); no brief text is ever an argument.
- **The launcher's own Python** (`sys.executable`, every link met resolving it, and its
  target) may not lie inside the data root or a temporary directory, and its install tree
  (as for a CLI, below) and `sys.base_prefix` (its standard library) are protected like a
  CLI's: no root may contain the interpreter, and no workspace or git directory may overlap
  those trees. This keeps runs away from the unsandboxed interpreter; it cannot detect an
  `xcrun` shim that ran something else instead, which the escalation rule closes (§9.7).

**Claude's temp directory.** Claude Code makes `/tmp/claude-<uid>` writable to its
sandboxed shell, and a sandboxed Codex orchestrator can write `/tmp`. (The base is
`CLAUDE_CODE_TMPDIR` if set, which the launcher never passes; a `clis` wrapper that sets it
moves the directory past this check.) The launcher refuses a Claude run (`refused`) if that
path exists and is a symlink, is not a directory, resolves elsewhere, is not owned by the
user or has a mode other than 0700. A missing one it creates with mode 0700 along with the
run directories, and it checks again right before starting the CLI, where a missing one is
refused too. The check can be raced, so it does not replace the denied paths of §9.2.

**Refused writable roots.** After `realpath`, every writable root (workspace, derived git
directory and job path) is refused if it is or contains the home directory, or is, contains
or lies inside the launcher's repo, the data root, `~/.claude` or `~/.codex`. The only
exceptions inside the data root are the run's own job files and its own `work/` (and its
`stage/`, if staged writes were ever used; they are not, §3.1); never its
`private/`, another run's directories or a parent of these. Workspaces and git directories
are also refused if they are or lie inside a hidden directory directly under home,
`~/Library` or a temporary directory, or contain a CLI executable the launcher would run or
a `PATH` directory searched before it. What a CLI depends on counts, for both providers' CLIs,
not just the configured path: every symlink met while resolving it (a root may not contain
one), the interpreter a `#!` script names (`/usr/bin/env <name>` looked up in the CLI's
`PATH`) and the **install tree** of the program and of that interpreter, which a workspace
or git directory may not overlap. The install tree is the outermost enclosing `*.app`
bundle, else the parent of a `bin/` directory, else the program's own directory; one that is
or contains home falls back to the program's directory (so `~/bin/claude` protects `~/bin`).
This covers wrapper scripts such as the Codex app's `bin/codex`, which runs
`../CodexCLI.app/Contents/MacOS/codex`; a wrapper that runs something outside its install
tree by other means is not followed, so `clis` should name the program itself or a wrapper
kept beside it. A link on the way to a CLI, or its interpreter, inside the data root or a
temporary directory is refused. The other provider's CLI counts only when it is configured
in `clis` or found on the lookup `PATH`; a configured one whose link or interpreter lies in
the data root or a temporary directory refuses the run even though the run doesn't use it.
Configure both `clis` entries whenever CLI work runs are used (a Codex orchestrator must
anyway), so both installs are always protected. Every root is also refused if it contains `config.md`, a link on the way to
it or its target (`config.md` may be a link into a dotfiles repo). A **workspace** is
refused if it is or lies inside a directory named `.git` or one that looks like a git
directory (`HEAD`, `objects/` and `refs/`: a bare repo); name the working tree as a kind
`git` workspace instead. Workspaces whose grants coincide (two worktrees of one repo share
`<common>/objects`; two sqlite files share a directory) are granted once; a path granted for
one workspace and protected for another is refused. Paths that go into a command (data root,
workspaces, git directories, job paths) may hold only letters, digits and `_ . @ + -` in
each part. A git directory inside the launcher's repo, or equal
to its git directory, is refused: there is no exemption. So a linked worktree of the running
harness checkout cannot be a CLI work run's workspace (its common git directory holds that
checkout's hooks and config); developing the harness with the harness needs a separate
clone, or native Claude work runs. Refusals name the root, the rule and what to do; they are
`refused` failures (§10.2).

**Allowed workspace roots.** `config.md` may list, at its top level,
`allowed_workspace_roots`: directories that may hold workspaces. It applies **on top of**
the refusals above and relaxes none of them (listing home, `/` or the harness repo permits
nothing they refuse).

```yaml
allowed_workspace_roots:
  - /Users/you/src
  - /Users/you/documents-workspace
```

- **What it covers:** every writable root a CLI work run gets for its workspaces: each
  workspace directory (for a file workspace such as sqlite, the **parent directory** that is
  granted) and each git directory granted with it. After `realpath`, each must be a listed
  directory or lie inside one. So a linked worktree also needs its main repository's git
  directories listed (list the main repository, or a directory containing both).
  `check-sandbox --writable` applies the same test to each path it is given (§9.8).
- **Unset, `null` or `[]` refuses:** no CLI work run may be given a workspace.
- **What it doesn't cover:** the run's own job files and `work/`; a work run without
  workspaces; review and decide runs, which get no write access to workspaces; native runs,
  other than through the Codex opt-in check (§9.8). Native Claude work runs are not checked.
- **Matching** is by directory identity after `realpath`, not by text: `/a/src-old` is not
  inside `/a/src`, letter case counts as the file system counts it, a symlinked workspace is
  judged by its target, and a listed path that is missing or not a directory allows nothing.
- **Entries** are absolute paths without `.` or `..` parts; `~` and variables are not
  expanded (a bare `~` is YAML null, which is not a path). An entry may not itself be a
  symlink, and no link met resolving it may sit in a directory that is in the data root, a
  temporary directory or a listed root, because whoever can write there could repoint it and
  so choose what is allowed. A value that is not a list, or any bad entry, refuses the whole
  run; the list is never partly applied.
- **Source:** only `config.md`, which neither a run nor a sandboxed Codex orchestrator can
  write. The same key in `project.md`, a type, a task, a brief or `defaults` is ignored.
- A refusal is `refused` (§10.2), names the field and says what to do. The launcher reads
  the list only for a run that is given workspaces, after the brief and CLI checks.

### 9.7 The Codex orchestrator (D-A)

A sandboxed Codex orchestrator must not be able to edit the launcher, its libraries or
`config.md`. Requirements:

- **Start command**, run by the user from `<data root>/projects`: `codex --no-daemon -s
  workspace-write -a on-request -c 'sandbox_workspace_write.writable_roots=[]' -c
  'sandbox_workspace_write.network_access=false' -c 'approvals_reviewer="user"' -c
  'web_search="disabled"' --disable plugins --disable apps --disable hooks -c
  mcp_servers.<id>.enabled=false` (one `-c` for each `[mcp_servers.<id>]` in the user's Codex
  config) `-c 'mcp_servers.codex_tui={command="/usr/bin/false",enabled=false}' -C
  <data root>/projects`.
  - The sandbox overrides remove extra writable roots and network access set in the user
    config, and beat a permission profile there.
  - `approvals_reviewer="user"` keeps a user setting from having escalations approved by an
    automatic reviewer.
  - The `codex_tui` entry removes the tools the interactive TUI otherwise adds
    (`create_thread`, `send_message_to_thread`, `create_worktree` and others), which Codex
    carries out outside the shell sandbox; the other MCP flags don't remove them.
  - (Task 007 tested `-a on-request`, the rule and this command in live sessions driven by a
    local stand-in model, never a real one.)
- The working directory `<data root>/projects` contains neither the harness repo nor
  `config.md`. The harness repo, the data root and `~/.codex` must not be inside a temporary
  directory (writable to the session).
- The data root, `projects/` and every directory below it, and every `runtime/*/work`, stay
  **untrusted** in Codex. A session can create `projects/<p>/.codex/` with config and rules;
  they load only if that directory is trusted.
- **Escalation:** only `start` and `run` run outside the sandbox (sandboxes don't nest and
  CLI runs need the network), through a user rules file under `~/.codex/rules/` that the user
  installs (`templates/codex-harness.rules`): `prefix_rule`s allowing exactly
  `["<python3>", "-I", "<harness>/bin/harness-run", "start", "--data-root", "<data root>",
  "--no-path-lookup"]` and the same for `run`. No project-scoped rules. A Codex
  orchestrator therefore needs both `clis` entries in `config.md`. The rule also matches
  extra arguments after the prefix, so the launcher refuses a second `--data-root` and
  unknown options (§8.1).
  - **`<python3>` is the real interpreter, not a shim.** The first program the escalated
    command runs must be one the sandboxed session cannot redirect. `/usr/bin/python3` (and so
    the `#!` line of `bin/harness-run`, and `/usr/bin/env python3`) is an `xcrun` shim that
    follows the per-user `xcrun_db` cache, which the orchestrator's sandbox can write
    (§9.9): a planted entry would run a program of the session's choice unsandboxed, before
    any launcher code. The user picks `<python3>` at install time, outside any session, as
    the interpreter inside `xcode-select -p` or `/Library/Developer/CommandLineTools`
    (for example `/Applications/Xcode.app/Contents/Developer/usr/bin/python3` or
    `/Library/Developer/CommandLineTools/usr/bin/python3`), found by listing that directory,
    not with `xcrun -f` or `which`, which read the same cache. The rules file, the documented
    commands and the orchestrator's invocation all use that path; the orchestrator never
    starts the command with `/usr/bin/` or `env`. How the user records it for the
    orchestrator (the installed rules file, which the session can read, or the setup
    instructions) is part of the setup documentation (task 007). The offline check
    `codex execpolicy check` matches the exact token list (with or without more arguments)
    and none of `/usr/bin/python3 …`, the bare `<harness>/bin/harness-run …`, `/usr/bin/env
    python3 …`, `python3 …`, the list without `-I` or without `--no-path-lookup` (task 004,
    `output/evidence/execpolicy/`).
- **No other allow rule.** The session loads every rule under `~/.codex/rules/`, and a
  matching `allow` rule runs outside the sandbox from any directory the session chooses. The
  user removes all `allow` rules but the harness's (task 007 showed one for `git push` running
  a planted hook unsandboxed) and never saves a new one from this session. Nothing in the
  launcher checks this.
- **At every session start** the Codex orchestrator confirms its working directory is
  `<data root>/projects` and runs `harness-run check-sandbox`; if either fails it changes
  nothing and tells the user how to restart.
- Tested (CLI probe) under this setup: the working directory and the job directories are
  writable; the launcher repo and its `.git`, `config.md`, the data root top level,
  `runtime/`, `~/.codex` (with `~/.codex/rules/`, where the escalation rule lives; task 007),
  `<start dir>/.codex/` and home are not; temp is.

### 9.8 Native Codex work runs (opt-in)

A native Codex subagent inherits the orchestrator's sandbox, which cannot write workspaces.

**Git workspaces are not supported.** Codex `workspace-write` keeps `.git` read-only even
inside a writable root, so such a run could edit files but not commit. Making git
directories writable would let the orchestrator itself change hooks and config, and a linked
worktree's common directory may be one that must stay protected (§9.6). So if any workspace
of the task is not declared kind `sqlite`, `folder` or `other` in `project.md`, the
orchestrator writes no brief and halts with `error`; the user removes `launch: native` or
sets `launch: cli`. (The check goes by the declared kind: a repository must be declared
`git`.)

For the other kinds, a user who sets `launch: native` adds each workspace directory (for
`sqlite`, the file's parent directory) as a writable directory on the orchestrator's start
command (only directories that pass the refused-roots rules, §9.6, and lie inside
`allowed_workspace_roots`). This widens the orchestrator itself: it, and every native run,
can then write those directories. The orchestrator runs `check-sandbox --data-root <data
root> --writable <dir>` for them before writing the run's brief (§7.6, §8.2 step 1); it
fails for a directory that is not writable or not inside a listed root, and for an unset or
empty list. This is a check the orchestrator is instructed to run, on the paths it passes:
nothing enforces it, it does not apply the refused-roots rules, and it does not look at
other writable directories on the start command.

### 9.9 Limits

- **Native runs are bound by instructions only.** Native subagents can't be given per-spawn
  sandboxes. A Claude Code native run has the orchestrator's permissions; a Codex native run
  inherits the orchestrator's sandbox, so it can write all of `projects/` (any job) and temp.
  Native review and decide runs write their own output file. Users who need enforcement set
  `launch: cli`.
- **Which runs are enforced by default.** A run is a CLI run, and so sandboxed, only when
  §7.6 makes it one. Under the default `review_provider: other`, a review is a CLI run when
  the work it reviews ran on the **orchestrator's** provider (then `other` differs from the
  orchestrator, rule 1). When the work ran on the other provider, `other` is the
  orchestrator's own provider and the review is **native and unenforced** unless something
  forces `cli`: for example a Claude Code orchestrator with `defaults.provider: codex` (the
  review is `claude / sonnet / native`), or a Codex orchestrator resuming a Claude job
  (§7.8 example 3). Decide runs default to provider `orchestrator`, so they are native by
  default too. Work runs are native on the orchestrator's provider unless rule 3 applies.
  For enforcement in all of these cases, set `launch: cli` (for reviews, in `defaults`, the
  reviewer type or the reviewer entry; for decide runs, in `defaults` or the `decider` type).
- **Packed refs in linked worktrees.** A CLI work run in a linked worktree can't write
  `<common>/packed-refs`, so git operations that rewrite it (deleting a packed ref, `git
  pack-refs`, some fetches) are expected to fail (untested), and git may print a
  `packed-refs.lock` error on a commit that still succeeds. Neither means the sandbox is
  broken.
- **Nested repositories.** For `folder`, `sqlite` and `other` workspaces the launcher
  checks only the root (a `<root>/.git` must be kind `git`; a root inside a git directory is
  refused). A repo nested deeper (`<root>/sub/.git`), a submodule's git directory, or one
  the run creates itself stays writable with its hooks and config, so git run there later
  outside a sandbox may run planted code. A scan before the run could not close this (the
  run can `git init` one), so treat such directories like any other the run wrote.
- **xcrun shims.** `/usr/bin/python3` and `/usr/bin/git` are `xcrun` shims. They run the
  tool named by an inherited `DEVELOPER_DIR` (tested in task 004, `output/evidence/xcrun/`)
  or by the per-user cache `<confstr DARWIN_USER_TEMP_DIR>/xcrun_db`, which a sandboxed
  Codex orchestrator can write (tested in task 004's round-2 security review: an edited entry
  made `/usr/bin/python3 -I` run another program; no generated run sandbox can write it).
  Closed by design: `start` and `run` are escalated only as `<python3> -I …` with the real
  interpreter (§9.7), so no shim runs before the launcher; the CLI's environment never
  carries `DEVELOPER_DIR`, `SDKROOT` or `TOOLCHAINS` (§9.6); the launcher runs no git; and
  `check-sandbox` notes when the cache is writable (§8.1). **Residuals:** the CLIs run by the
  launcher may themselves call `/usr/bin/git` or another shim, outside any sandbox for their
  own parent process (task 004 found no such call at startup; later calls are untested), and
  Codex runs an escalated command in `zsh -lc`, which reads the user's own `~/.zshenv` and
  `~/.zprofile` (the sandbox cannot write them, CLI probe §10). Anything else run
  unsandboxed through a shim (the user's own `git`, `python3`) after a sandboxed Codex
  session can follow a planted cache entry; the cache is rebuilt by `xcrun` on later calls.
- **Git hooks and config.** Work runs need write access to git directories to commit. The
  protected files (§9.3) close every redirect route tested, but the rest of `.git` stays
  writable (submodules' `.git/modules`, `info/`, objects, refs, worktrees the run adds
  itself). Git run later outside a sandbox in a workspace a CLI work run wrote may run code
  that run planted. The launcher runs no git in workspaces; people and the orchestrator
  should inspect `.git` before trusting it.
- **What a sandboxed Codex orchestrator can still do:** write anything under `projects/`
  (all jobs' files, `project.md`, task files, briefs, `projects/AGENTS.md`) and temp; so it
  can point a CLI work run at any directory inside `allowed_workspace_roots` that the
  refused-roots rules allow, including one whose files the user later executes. A broad
  listed root (home, say) leaves only those rules; narrow roots limit it more. It can make a Codex run fail by planting a link, but
  not redirect a write. It cannot reach the launcher, its libraries, `config.md` or
  `~/.codex` from its own sandbox, provided no other `allow` rule is installed and the user
  approves no other escalation (§9.7). Through a Claude CLI run, see the next item.
  `projects/AGENTS.md` is instructions, not a boundary.
- **Redirected Claude temp directory.** The orchestrator can write `/tmp`, so it could try
  to replace `/tmp/claude-<uid>` with a link while it launches a Claude run, whose brief
  it writes. Tested with Claude Code 2.1.332 on a stand-in base directory (task 007; the
  live directory was never moved): Claude refused to start on a link planted beforehand,
  but a link swapped in after startup, while Claude waited for its prompt, **did** give
  the run's shell write access to the link's target (a swap between two Bash calls instead
  made Claude refuse further sandboxed commands; one test, control without the deny list).
  With the denied paths of §9.2, writes, creations and renames (an ancestor included) of
  stand-ins for the launcher, `config.md`, `context/`, `types/`, `~/.codex`, `~/.claude`,
  `~/.zshenv` and `~/.zprofile` were then refused. So was making `.git` (file, directory,
  rename into place, link or upper-case name) in the run's directory, `runtime/`, the data
  root, home and `projects/`, and `projects/.codex`, in review and work runs, with a
  control. What remains if a swap wins: the run can write anything else the user owns that
  is not on the list (other repositories, `~/bin`, a user-writable `/opt/homebrew`, hidden
  directories such as `~/.cargo`, targets of links *inside* a denied directory, other
  runs' directories under `runtime/`, a `.git` inside one of those included; new entries
  other than `.git` at the data root's top level and in the directories above it), and
  Claude's own unsandboxed process writes its temp files into the target. Code run later
  from such a place runs as the user and could change the launcher. Untested: the live
  path, how hard a swap is to time against a launched run (whose prompt arrives at once),
  and links planted inside the directory. Excluding temp from the orchestrator's sandbox
  (`sandbox_workspace_write.exclude_slash_tmp=true`, with `exclude_tmpdir_env_var=true`)
  removes the planting step; it is not part of the start command because shell
  here-documents and `mktemp` then fail (task 007, `codex sandbox`).
- **What startup files load:** denying `~/.zshenv`, `~/.zprofile` and `~/.zlogin` doesn't
  protect what they source or run. If that lies where the user can write (`brew shellenv`
  under `/opt/homebrew`, `~/.cargo/env`, nvm), a CLI work run granted that directory, or a
  Claude run that wins the swap above, can change code that the next escalated command's
  `zsh -lc` runs unsandboxed, with no further step by the user. The user keeps these files
  absent or limited to root-owned paths; the launcher doesn't check this.
- **Data root in a git work tree:** if the data root or a directory above it is a git work
  tree, both CLIs run the `/usr/bin/git` shim outside their sandbox at startup, which a
  planted `xcrun_db` entry redirects (task 004 security review). Only the native setup in §3
  permits this layout. The launcher cannot detect every existing Git work tree. A Claude run can't create
  one on the way to a later run's directory, even if its temp grant is redirected (the
  `.git` entries of §9.2). Observed once per layout with a logging `git` first on `PATH`
  (Claude Code 2.1.332, Codex CLI 0.171.0-alpha.13.2, review commands): both started `git`
  at startup with a `.git` at the data root, and neither did with no repo or with a
  bare-repo shape there (`HEAD`, `objects/`, `refs/`). The bare shape is not denied: a
  redirected run could create it, and `git` itself, run from below by the user or another
  program, would discover it (checked with `rev-parse`). A call by absolute path would not
  have been seen. In the logged calls with a `.git`, Codex passed
  `safe.bareRepository=explicit` on every one and Claude on all but its two `git remote`
  calls; with that setting `git` does not pick up a bare repository by walking up. A `git`
  run with default settings, by the user or a shell prompt for example, does.
- **A run's own `work/`** is writable by the run and has no `.git` deny of the launcher's.
  No later run starts at or below it. In the swap tests Claude Code refused a write to
  `work/.git/config`, in the controls without the deny list too (its own protection). Other
  ways of making a repository there, and whether a CLI runs `git` there outside its sandbox
  later in the same run, are untested (Codex runs too).
- **Claude residuals:** `/tmp/claude-<uid>` is writable by every Claude CLI run (it can't be
  closed without breaking the Bash tool); it also holds a Claude Code orchestrator's
  scratchpad and background-task files, so the orchestrator reads results only from the
  data root. The Bash tool sources `~/.zshrc`. Built-in plugins and bundled skills load.
- **Codex residuals:** commands run through `/bin/zsh -lc`. A rejected `apply_patch` or a
  tool call that cannot start shows only on stderr. Built-in skills and the sub-agent
  tools load (§9.4).
- **Claude Code orchestrator sandbox:** Seatbelt sandboxes don't nest, so `harness-run
  start` must run outside a Claude Code Bash sandbox (untested; see the README).

## 10. Halting and failure

### 10.1 When a job halts

A job halts when:

- a task is rejected (§14);
- a run (native or CLI, any kind) reports `status: halt` with a `halt_reason`, or a decision
  says `decision: halt`. Any run can do this. Halting is how a frozen plan gets changed: the
  job stops and a person decides;
- a run fails: a CLI failure (§10.2, including a launcher refusal), or an invalid output from
  a native run (§11.1);
- `resolve` or a pre-launch check fails (§8.2), before any brief of the group is written;
- the one-rerun limit for interrupted runs is reached (§11.3);
- the orchestrator hits a situation the rules and a decider can't resolve.

**Halting runs.** The runs a halt supersedes are the round's current runs that are
**halting**: an out-of-bounds ruling (§14, cause `halt`, reason `error`), a succeeded run whose output says `status: halt` or `decision: halt` (cause
`halt`); a `failed` run (cause `failed`); an `interrupted` run that reaches the one-rerun
limit (cause `interrupted`, §11.3). Nothing else is superseded by a halt: other successful
outputs and valid rejections stay in place, and an `interrupted` run below the limit is left as it
is and rerun after the resume (§11.3).

**Halt procedure.** In this order:

1. **Wait** until no run of the round is `running` (§12.3). The orchestrator never halts
   while a run of the round is still running, whatever caused the halt.
2. **Classify** every current run of the round (§11.1) and collect the halting runs. Choose
   one `<time>` (`YYYYMMDD-HHMMSS`) for the halt; each halting run's superseded names follow
   from its brief path, its cause and that time (§11.4).
3. **Write `job.md`**: `status: halted` and the `halt` fields below, including
   `halt.superseded`, the list of every halting run's superseded brief path; and one log line.
4. **Supersede** each halting run (§11.4): output, then `.cli/`, then brief.
5. **Tell the user** the reason and `halt.detail`; for a failure, which provider failed, why
   and where the log is, and that they can change the setting and resume; and the questions
   of **every** `needs-human` run among the halting runs, each with its superseded output
   path.

`job.md` is written before the renames, so a session that dies part way leaves a halted job
whose `halt.superseded` says exactly what is still to be renamed (§11.2 step 2). A halt with
no halting run (a rejection, a `resolve` or pre-launch error, a rule the orchestrator can't
apply) has an empty `halt.superseded`.

| Field | Meaning |
|---|---|
| `halt.reason` | `blocked`, `attempts-exhausted`, `plan-flaw`, `needs-human` or `error` |
| `halt.task` | the task |
| `halt.detail` | a citation: the selected run's superseded output path; for a CLI failure its superseded `status.json`; for a run with neither (an interrupted native run) its superseded brief; for a halt with no run, the message |
| `halt.provider` | failures only (CLI, or a native invalid output): the selected run's provider |
| `halt.category` | failures only: the failure category (§10.2); a native invalid output is `invalid-output` |
| `halt.log` | failures only: for a CLI run, the superseded `events.jsonl` path; `null` for a refusal or a native run |
| `halt.superseded` | the superseded brief paths of every halting run, in the order below; empty if none |

**Which run fills `halt`.** Order the halting runs: failed runs first, then runs that
reported a halt or returned a disallowed ruling, then interrupted runs at the limit; within each, the work run, then reviews
in the task's reviewer order, then the decision. `halt` is filled from the first; the others
are listed in `halt.superseded` and named in the log line. A failed run's reason is `error`;
a run's `halt_reason` (or a decision's `decision: halt` with its `halt_reason`) becomes
`halt.reason`; an interrupted run at the limit, a `resolve` error, a pre-launch check and a
rule the orchestrator can't apply have reason `error`.

**Runs that need the user.** A run cannot ask questions while it runs, and nobody can type
into a CLI run. A run that needs a person's answer writes (or returns) `status: halt`,
`halt_reason: needs-human` and its questions in the body. It is a halting run, and the
orchestrator relays its questions with the superseded output's path even when another run
fills `halt`. The person writes the answers into the task's `task.md` under `## Answers`
(allowed while the job is halted) and asks the orchestrator to resume; the next brief for
that step points to both (§11.5).

### 10.2 CLI failures

A CLI run fails when it doesn't succeed (§11.1). A failure is not retried and never
switches provider: the failed run is a halting run (cause `failed`) and the job halts with
reason `error` (§10.1). Categories:

| Category | Meaning |
|---|---|
| `missing-binary` | The CLI is not configured, not found or not executable |
| `not-logged-in` | Authentication failed (Claude `authentication_failed`; Codex repeated 401 errors) |
| `usage-limit` | Out of usage (Claude `rate_limit`, status 429, "You've hit your … limit"; Codex usage or rate limit messages, untested) |
| `bad-request` | The model or effort was rejected (Claude `model_not_found`, `invalid_request`; Codex `turn.failed` with an invalid request or unsupported value) |
| `refused` | The launcher refused the brief (validation, writable-root, allowed-workspace-root, CLI-location or Claude temp directory rules), with its message; recorded by `start` in `status.json` (§8.1) |
| `invalid-output` | The process succeeded but the output is missing, not a regular file or not valid (§6.1) |
| `launch-error` | The supervisor could not start the CLI |
| `crash` | Anything else, including unknown errors |

Claude failures are decided on `is_error` and the exit code, never `subtype`; the category
comes from the assistant event's `error` field (`authentication_failed`, `rate_limit`,
`model_not_found`, `invalid_request`), else `api_error_status` 429 (usage) or 400/404
(bad request), else the usage-limit text. Codex categories come from `turn.failed` and
`error` messages and the stderr tail: a usage or rate-limit text is `usage-limit`, two or
more `401`/`Unauthorized` errors without a completed turn are `not-logged-in`, a failed turn
with `invalid_request_error`, `unsupported_value` or "not supported" is `bad-request`.
Codex `item.completed` items of type `error` (warnings such as "Falling back…") and
permission denials never fail a run. On failure,
the launcher renames any output file to `<name>.incomplete-<YYYYMMDD-HHMMSS>.md`, so it is
never read as a result.

**Resuming a halted job.** While the job is halted, the owner may amend instructions under §20,
change `project.md` and `config.md` settings, or reset
tasks, then ask the orchestrator to resume. The orchestrator then sets `status: running`,
sets `halt: null` and logs the old halt and what changed (§11.2). Because the halting runs
were superseded, their steps have no current brief and are launched afresh with re-resolved
settings. A person who sets `status: running` by hand gets the same: the orchestrator treats
a `running` job whose `halt` is not `null` as a resume.

**Resetting a task.** To run a task again from the start (a `done` or `rejected` task, or one
halted part way), the person sets its status in `job.md` to `pending`. The orchestrator
never sets a task with files back to `pending` itself, and sets a task `running` before it
creates the task's `attempts/` (§13), so **a task that is `pending` in `job.md` and has an
`attempts/` directory is a reset**. At the next session start of a running job (§11.2
step 4), before anything else runs, the orchestrator archives it with one `<time>`:
`attempts/` → `attempts.reset-<time>/`, `output/` → `output.reset-<time>/` (if present),
`record.md` → `record.reset-<time>.md` (if present), and logs it. The task then starts at
attempt 1, round 1, as if new. Archived files are never results, never classified and never
count toward any limit. `task.md` is not touched: `## Answers` survives a reset, and the
person removes answers that no longer apply. Resetting does not undo workspace changes; the
person does that, or lists them for the new attempt in `task.md`. Resetting a task does not
reset the tasks that depend on it.

## 11. Starting, resuming and recovery

The orchestrator always starts a session the same way, so starting fresh and resuming are
the same thing, from either runtime. Everything is decided from files.

**One orchestrator session per job.** Only one session may orchestrate a job at a time. A
native run of a live session looks `interrupted` to a second session, which would rerun it
beside the first. Before starting or resuming a job from another runtime or terminal, the
person closes the session that ran it.

### 11.1 Run states

A step's current run is in one of these states. Runs are classified only after unfinished
supersedes are finished (§11.2 step 2), and only in the running task's current round (its
latest attempt's latest round).

| State | How it is known |
|---|---|
| `not-started` | The brief has `launch: cli`, and there is neither a `<name>.cli/` nor an output file |
| `running` | CLI: `harness-run status` reports it (the supervisor holds `lock`) |
| `succeeded` | CLI: `status` reports it: the process exited 0, the stream ended in the CLI's success result (Claude `result` with `is_error: false`; Codex `turn.completed`) and the output file is valid now. Native: the output file is valid (§6.1) |
| `failed` | CLI: `status` reports it, with a category (§10.2), including a refusal by `start` (§8.1) and a `status.json` that says `succeeded` but whose output is no longer valid (`invalid-output`). Native: the output file is a regular file with a `status` but is otherwise invalid (§6.1) (`invalid-output`) |
| `interrupted` | CLI: `<name>.cli/` exists but no process holds the lock and the run neither succeeded nor failed (including a `.cli/` with no `status.json`, and a valid output whose supervisor died before recording it). Native (or a brief without `launch`, written before this change): the output file is missing, not a regular file, or has no `status` |

`status.json` (launcher only) holds at least `state` (`running`, `succeeded`, `failed`),
`run_id`, `provider`, `started`, `finished`, `exit_code`, `category`, `message`,
`activity` (`time`, `summary`) and `log`; also `kind`, `brief`, `output`, `output_mode`,
`supervisor_pid`, `cli_pid`, `events` and `ignored_lines`, for people. `status` and `wait`
combine it with the lock and the output file to report `interrupted` or `failed`: they
test the lock first and read `status.json` second; a final state (`succeeded`, `failed`)
holds whatever the lock says (a process the CLI left behind may still hold it), and
`running`, or no readable `status.json`, is `running` while the lock is held and
`interrupted` once it is free. When the lock cannot be tested at all, the run is reported
`running` with a note, never `interrupted`. A valid output with `status: halt` or
`decision: halt` is a succeeded run that is a halting run (§10.1).

Invalid output is handled the same way for every kind and launch method: a `failed` run with
category `invalid-output`, superseded with cause `failed`, and the job halts with `error`.
Only a valid but malformed review goes to a decider (§14).

**Anomalies.** A CLI brief with an output file but no `<name>.cli/`, or an output file or
`<name>.cli/` with no current brief and no unfinished supersede it belongs to (§11.4), is
never a result: the orchestrator halts with `error` naming it and supersedes nothing. A
person moves it aside and resumes.

### 11.2 Session start

1. **Read** `config.md`, `project.md` and the job's `job.md`. A Codex orchestrator also checks
   its working directory and runs `check-sandbox` (§9.7).
2. **Finish unfinished supersedes** (§11.4), whatever the job's status:
   - for each path in `halt.superseded` that doesn't exist yet: rename what is still current
     of that step (output, then `.cli/`, then brief) to the names that path implies;
   - in the running task's current round, for each step with a superseded output or `.cli/`
     named `…-<cause>-<time>` but no `<name>.brief.superseded-<cause>-<time>.md`: rename
     what is still current of that step (`.cli/`, then brief) with the same `<cause>-<time>`.
3. **Gate on the job's status:**
   - `halted`, and the person did not ask to resume: report `halt` (and the questions of
     every `needs-human` run in `halt.superseded`) and stop. Nothing is started.
   - `halted` and the person asks to resume, or `running` with `halt` not `null` (set by
     hand): first supersede, with cause `halt`, any current output in the halted task's
     current round still in place with `status: halt` or `decision: halt`, and with cause
     `failed` any current `failed` CLI run there (jobs halted by earlier harness versions,
     which superseded nothing); then set `status: running`, set `halt: null` and log the
     resume (§10.2). A task rejected as `blocked` or `attempts-exhausted` stays rejected
     unless the person resets it.
   - `done` or `abandoned`: report it and stop.
4. **Archive resets** (§10.2) of every task that is `pending` with an `attempts/` directory.
   Before accepting a done record for running 000-plan in step 5, apply
   the publication guard, including archive and restore on a blocked route.
   Never infer approval from record status alone.
5. **Make `job.md` match the files** for the running task only: its current attempt and
   round from the latest unarchived directories, and `done` if its `record.md` says so (if
   it says `rejected`, set the task `rejected` and halt with the rejection's reason, §14).
   This never changes a `pending`, `done` or `rejected` task's status, so it never undoes a
   reset. If no task is `running`, go to step 8.
6. **Wait** until no run of the current round is `running` (§12.3). Never start a second
   copy of a running run.
7. **Classify** each current run of the current round (§11.1):
   - If any is halting (a halt output, `failed`, or `interrupted` at the limit, §11.3), apply
     the halt procedure (§10.1) and stop.
   - Otherwise supersede each `interrupted` run with cause `interrupted` (§11.3); its step
     is relaunched in step 8. `succeeded` runs are used.
8. **Carry on with the loop**: start `not-started` briefs; launch (§8.2) each step of the
   current round that is due and has no current brief (the rerun of a run superseded in
   step 7, a step whose halting run was superseded before the resume, or the next step);
   and apply §13–§14.

A model orchestrator that started a session with a request other than resuming (for example
"run job X") on a `halted` job takes the first branch of step 3.

### 11.3 Interrupted runs and the one-rerun limit

An interrupted run below the limit is superseded with cause `interrupted` (not a halt; no
`job.md` change) and its step is run once more with a new, re-resolved brief that lists it
(§11.5). Only files named `<name>.brief.superseded-interrupted-*` in the step's directory
count toward the limit; `failed` and `halt` supersessions, `.incomplete-` files and files
under `*.reset-*` never do. If such a file already exists when another interruption of the
step is found, that run is a halting run with cause `interrupted` and the job halts with
`error` (§10.1). After the person resumes, the step is launched once more (its directory
then holds two such files); a further interruption halts again.

When a halt happens for another reason, an interrupted run of the same round below the limit
is left as it is; after the resume, step 7 of §11.2 supersedes and reruns it (counting it).

### 11.4 Superseding

To supersede a run is to rename its output file (if any), then its `<name>.cli/` (if any),
then its `<name>.brief.md`, **in that order**, to `<name>.superseded-<cause>-<time>.md`,
`<name>.cli.superseded-<cause>-<time>/` and `<name>.brief.superseded-<cause>-<time>.md`,
with one `<cause>-<time>` (`YYYYMMDD-HHMMSS`) for all three. The renamed brief is the
**commit marker**: a supersede is complete when it exists. A step with a superseded output
or `.cli/` whose matching `<name>.brief.superseded-<cause>-<time>.md` does not exist has an
unfinished supersede, which the next session finishes with the same `<cause>-<time>`
(§11.2 step 2) before it classifies anything; older, complete supersedes beside a current
brief are normal and are left alone. For a halt, `job.md` is written before any rename and
names every target in `halt.superseded` (§10.1).

Nothing is deleted; `.incomplete-` files keep their names. Causes:

- `interrupted`: the run was interrupted (§11.3).
- `failed`: a CLI run failed (including a `start` refusal, so a CLI run that never started
  is `failed`, never `interrupted`), or a native output was invalid.
- `halt`: the run, native or CLI, reported `status: halt`, or a decision says
  `decision: halt`.

**Not superseded:** rejections. Reviews with `verdict: reject` and decisions with
`decision: reject` stay in place as the round's record and follow the rejection rules
(§14), as do successful reviews in a round where another run halted.

Because the orchestrator supersedes every halting run as part of halting, on resume there is
no old result to trip over: each such step has no current brief and is launched afresh. A
superseded file is never used as a result.

### 11.5 Telling the next run

Whenever the orchestrator writes a brief for a step that has superseded files (outside
`*.reset-*`), whatever the cause, the brief lists each superseded run: its brief path, its
output path if any, the cause, and the reason: the `halt_reason` or `decision: halt` of the
superseded output, or the `category` in the superseded `status.json`, where there is one
(`invalid-output` for a native invalid output). For `needs-human` it also points to the
questions in the superseded output and to `## Answers` in the task's `task.md`.

A work run given such a list checks its workspaces and the task's `output/` for half-made
changes from those runs, finishes or undoes them, records what it found, and includes every
surviving change (also those listed in a superseded `work.md`, which it may read for this)
in its own `workspace_changes`, so a later retry can undo the whole attempt. The retry rule
for rejected attempts (§14) is unchanged.

### 11.6 Recovery examples

Each starts a new session on the files described. `T` is a `YYYYMMDD-HHMMSS` time.

1. **Crash during a halt.** Round 2 of `004-x`: `reviews/a.md` says `status: halt`,
   `needs-human`; `reviews/b.cli/status.json` says `failed`, `usage-limit`. The session wrote
   `job.md` (`halted`, `halt.superseded`: `b.brief.superseded-failed-T.md`,
   `a.brief.superseded-halt-T.md`; `halt` filled from `b`), renamed `b.cli/` →
   `b.cli.superseded-failed-T/` (`b` has no output: the launcher renamed it `.incomplete-`),
   then died. Step 2: `b.brief.superseded-failed-T.md`
   doesn't exist, so `b.brief.md` is renamed to it; `a.md`, then `a.brief.md`, are renamed
   with `halt-T`. Step 3: the job is halted and no resume was asked: report the usage limit
   and `a`'s questions; stop.
2. **Crash during an interrupted supersede.** `work.brief.md` (native) is current, and
   `work.superseded-interrupted-T.md` exists with no `work.brief.superseded-interrupted-T.md`.
   Step 2 renames `work.brief.md` to it. Step 7 has nothing to classify for `work`; step 8
   launches the work step again with a brief listing the superseded run. Had the brief not
   been renamed, the native run would have read as `interrupted` a second time and wrongly
   used up the rerun.
3. **Reset.** `job.md` has `003-x: pending` after a halt; `tasks/003-x/attempts/` and
   `output/` exist. The person asks to resume. Step 3 sets `running`; step 4 renames them to
   `attempts.reset-T/` and `output.reset-T/`; step 5 leaves `003-x` `pending`. The loop later
   sets `003-x` `running` and writes `attempts/01/rounds/01/work.brief.md`. `task.md` and its
   `## Answers` are unchanged.
4. **Refusal among reviewers.** Both reviewers resolve; both briefs are written; one `start`
   call reports `a` `started` and `b` `refused` (a workspace path is refused), writing
   `b.cli/status.json` with `failed`, `refused`. The orchestrator waits until `a` finishes
   (§10.1 step 1), then halts: `b` is failed, superseded with `failed-T`, `halt.category:
   refused`, `halt.log: null`; `a`, if it succeeded, stays. On resume, only `b`'s step is
   launched. Had the session died before halting, the next session finds `b` `failed` and
   halts the same way; it never restarts `b` as `not-started`.
5. **Resolve error for the second reviewer.** `resolve` fails for reviewer `b` (a typo in its
   type). No review brief is written for either reviewer; the job halts with `error`, the
   message in `halt.detail`, `halt.superseded: []`. On resume, both reviewers are resolved
   again and launched together.

## 12. Concurrency, long runs and progress

### 12.1 Concurrency

- One job runs at a time.
- One task runs at a time within a job.
- Within a round, all review runs execute in parallel, native and CLI mixed: the
  orchestrator starts every CLI reviewer first (one `start` call may take several briefs),
  then spawns every native one, and waits for all of them before reading any. Everything
  else is sequential.
- One orchestrator session per job (§11).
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
`tasks/<id>/task.md`. From then on the plan is frozen. If `000-plan` is `done` but `job.md`
lists no other task (publishing failed or was cut short), the orchestrator publishes before
doing anything else, keeping only byte-identical copies, subject to the pre-publication guard in §14.

The orchestrator then runs tasks one at a time in plan order. A task is runnable when it
is `pending` and every task in its `depends_on` is `done`. The orchestrator sets a task
`running` in `job.md` (with its attempt and round) **before** it creates anything under the
task's `attempts/`, so a `pending` task with an `attempts/` directory is always a person's
reset (§10.2).

The job is `done` only when **every** task is `done`. If no task is runnable or running
while some task is not `done` (a task is `rejected`, or a `pending` task depends on one that
is not `done`), the orchestrator halts again with the rejected task's reason (`blocked` or
`attempts-exhausted`, the rejecting review or decision in `halt.detail`), or with `error`
naming the stuck tasks, and tells the person which task to reset or remove.

### Runner observations

Use `harness-run timing --data-root ROOT --job DIR EVENT` in the orchestrator
sandbox only. Serialize observations. Use show for a read-only summary,
show --detail for events and intervals, and probe to check clock availability
inside the actual sandbox. Timing errors or missing clocks are warnings.
Report them, continue normal classification and checkpointing, and leave
missing time unknown. Never delete or replace damaged evidence to proceed.
After owner archival of a damaged or foreign journal start a fresh segment.
Do not complete tokens from a lost segment.

Record resume at creation and each new active session after branch checks.
Never on status-only requests. Resume abandons outstanding observations,
including recovered CLI runs. Continue waiting for them without reissuing
or completing abandoned tokens. Record pause only for an explicit stop
or halt when quiescent, immediately before the final save. Never pause for
routine checkpoints, including long runs, or resume just because a save
returned. On clone or rollback use recover instead of resume, treating the
boundary as unknown even after a pause. Use wait then ready around explicit
idle waits without runs.

Before each dispatch record launch --brief JOB-RELATIVE-PATH --source cli|native.
Use the returned random run token for complete --run TOKEN on first observed
terminal result, interrupt --run TOKEN on uncertain or refused dispatch or
interruption. Preserve token and original and superseded paths in job.md.
Never infer timestamps from provider reports. No run or escalated command
writes timing.json. CLI supervisors record runner process bounds in their
own status.json. Complete imports those bounds before supersession.

timing.json is an ordered array with contiguous sequence from one, original
job and brief identities and version 2 on new events. Preserve legacy entries
without inventing observations. Order ties by sequence. Use suspend-inclusive
CLOCK_BOOTTIME on Linux and CLOCK_MONOTONIC on macOS, with awake clock
comparison for suspend detection. Use Linux boot_id or macOS
kern.bootsessionuuid. Wall time is diagnostic only. Unknown boot, incompatible
domain or reversed readings invalidate spans across that boundary. Report
null lengths and an unmeasured count separately from measurable totals.
Compare dispatch-to-observation time separately from active coverage.
CLI active covers only matched supervisor spawn-to-exit bounds, native active
is an estimate for promptly observed runs up to 60 seconds. Longer native
spans, suspected suspend, delayed polling outside process bounds, interrupted
runs and gaps without matched evidence remain unknown unless independently
covered. This measures elapsed execution, not CPU or model effort.
Count active union once, aggregate per run separately. Count waiting or paused
only inside matched wait/ready or pause/resume. No extrapolation past the last
event. Use bounded locking, validated 8 MiB snapshots and synced atomic
replacement. Retry identical terminal observations idempotently.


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

### Planning checks

Pass these instructions in every 000-plan work and review brief, including
overrides under review_rules_version 4. The independent reviewer must repeat
the checks against original evidence and report incompatible contracts as
high or critical with both task citations. The orchestrator only routes results.

Check the request against current workspace evidence. Cite existing interfaces,
configuration, dependencies, constraints and completed work. Separate verified
facts from uncertain assumptions. Cover all requested scope exactly once in
focused sessions. Trace each input to an existing artifact or earlier dependency,
removing missing, circular, forward and needless edges. Compare producer and
consumer paths, names, units, field types, schemas, interfaces, ownership and behavior. Check that
overlapping edits preserve earlier guarantees. Give each task concrete checks,
expected results and a way for consumers to verify prerequisites.

### Rules after each round

These apply once every review of the round has succeeded. A failed, halted or interrupted
review is handled first (§10, §11).

Let `R` be this round's number and `max` the task's `max_rounds` (task, then project
`defaults`, then config `defaults`, then 3). Check the rows in order and apply the first that
matches.

| # | Condition | Action |
|---|---|---|
| 1 | Explicit reject with a valid type | Rejection (blocked takes priority over poor-attempt). At the limit with open criticals or highs require one decider to document each before applying this rejection |
| 2 | Malformed or ambiguous review or unclear case | One decider to resolve it |
| 3 | No open critical or high | Task done |
| 4 | At or beyond the limit, even round one | One decider for every open critical and high. Ordinary task: justify each carry and proceed, or reject. Plan: reject or halt for the owner |
| 5 | Round two or later, or any non-repairable critical or high | One decider for every open critical and high |
| 6 | Other first round | Revise directly, answering every critical and high |

Check required fields, verdict, rejection type and counts against finding headings.
Optional review frontmatter `non_repairable` lists distinct local critical/high IDs
(e.g. `[H1]`) explained in the body. Omission means none. Invalid flags or inconsistent
reviews go to row 2. Never infer repairability from prose.

Give the decider the remaining budget, plan status, all current reviews, paths to all
earlier reviews of this task across attempts, and existing carried finding citations
from every completed task's record. From round two require a recurrence assessment
across rounds and tasks in the same ruling, including at the limit.

While rounds remain, any open critical or plan high requires revision if continuing.
This bars proceeding and deferral, but a decider can reject a blocked or poor attempt
or halt with a reason, including when resolving an untyped rejection. Require a
general fix and regression cases for each critical being revised. For ordinary highs
require a fix or justified deferral. At the limit with open findings follow row 4.

After classification use `harness-run review-route --job DIR --task ID
--round R --max-rounds MAX` with current limits. Add --ambiguous if needed.
Job mode derives the attempt from job.md, the review roster from task.md,
flags and citations from every current assigned review, and the ruling from
decision.md. Never transcribe reasons into shell arguments. Flag-only calls
are diagnostic and cannot authorize limit decisions or plan publication.
Use --recorded-plan for recovery as below. A nonzero exit stops publication.
On missing reviews (review), complete or recover the missing steps first.
If the roster or evidence is inconsistent, halt for repair. Never drop a role.

Validate completed decisions including decision: halt before halting.
In every decider brief require version 2 decision frontmatter. At the limit
include rulings, a list of maps with finding (full job-relative review path
plus #ID), action (carry, reject, halt or dismiss), and reason per critical
and high. Include recurrence text from round two. For each dismissal at any
round require matching dismissed_findings and a dismiss row with a reason
and counterevidence (specific file and line as path:line). Dismiss only
demonstrably spurious reports. A real issue remains open even if deferred.
The decider verifies substance. Missing or unclear proof requires owner halt.
Reject with the binding review type when present. An ordinary task can halt
for plan-flaw or needs-human or unresolved ambiguity without accepting work.
An incomplete status: halt stops the run without authorizing completion.
A stale decision cannot override direct revision or rejection.

`decide` means launch one decider. `revise`, `proceed`, `reject` and `halt` mean
next round, task done, rejection and halting run respectively. `supersede` or a
missing required ruling means a halting decision run even if the output says
proceed. Keep the task running, log the violated rule, set halt reason `error`
and supersede the decision (cause `halt`, including its brief in halt.superseded)
using the normal halt sequence. On resume reapply the table with current limits
and describe the violation to the replacement decider if still needed.

Before writing a successful plan record or marking 000-plan done, and again before
publication, reconcile final review headings with the validated decision and record.
Require all assigned reviews and rerun review-route, requiring proceed even
for a done record. Pass --recorded-plan before copying or recovering a recorded
000-plan. The launcher verifies the source task IDs and byte-compares
existing destinations before returning proceed. On conflict halt for owner
repair and recheck. Any non-proceed route then returns restore. Restore the task as
below and reroute without this flag before acting on the decision.
Exclude explicitly dismissed findings only. Never publish with open criticals or
highs. If recovering an already recorded but unpublished blocked plan with no
downstream tasks, archive its premature record as `record.unpublished-<time>.md`
before restoring 000-plan to running at the same attempt and round with
current_task set to 000-plan. If interrupted after the rename, finish restoring
the task from the archived record before trying publication again. Log the
recovery and reapply the table. Preserve historical records. If publication
already copied files, require byte equality with every approved source on
every retry. Halt on stale or extra copies for owner reconciliation before reuse.
Check for an archived unpublished record even before reporting a done job.
If downstream tasks exist, halt for the owner instead of rolling them back.

After a resume, these rules are applied again to the round's current reviews, with the
settings as they now are (a person may have changed `max_rounds`). A decision step whose
halting decision was superseded is launched again only if the rules still call for a
decider.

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
  `model`, `effort`, `launch`, `launch_reason`, and `result`: `succeeded`,
  `superseded-<cause>`, or `incomplete` (a `<name>.brief.incomplete-*` brief left by an
  earlier harness version). A field a brief lacks (briefs written before this change have no
  `provider`, `launch` or `launch_reason`) is written `null`. Runs under `*.reset-*` are not
  listed; the archived `record.reset-<time>.md` keeps them. The orchestrator writes it from
  the briefs and file names, without judgment.

### Read-only audit

`harness-run audit --job DIR` reads a job snapshot without launching runs or
repairing state. Report discrepancies together by job-relative path (exit 1,
clean 0). Check job and task state, terminal record identity and counters, run
inventory and ordering against briefs, and carried citations against actual
finding headings. Only explicit `plan_imported: true` in job.md excuses a missing
done 000-plan record, and only without an attempts directory. Compare plan,
task directories and job entries. Check contiguous attempts and rounds, current
and completed history, valid successful outputs (§6.1), citation provenance and
final findings against the record. A running step can be awaiting its output.
Legacy records may omit runs or nullable metadata absent from the brief. Inspect
the actual history even then. Never infer import from missing history or rewrite old records.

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
- Folder protections beyond `allowed_workspace_roots` (§9.6), and applying it to native
  Claude work runs

## 19. Stage two mechanical operations

These commands run **inside** the orchestrator sandbox, never under launch
escalation. Each takes --job DIR [--data-root DIR]. Use resolve's root and
role precedence. No Git, model, reset, owner approval or substantive judgment
authority is delegated. Prefer these commands over hand assembly in §§10–14.
Keep the existing launch, timing, owner resume and checkpoint protocols.

* book --orchestrator claude|codex prepares the next group or commits one
  evidence-backed transition. Wait for all launches before advancing.
  A returned brief is a request to reconcile status, never permission to
  launch a second copy. Use --interrupt TOKEN only after confirming a
  missing native run stopped. List multiple confirmed interruptions together. Finish interrupted renames first. The brief
  moves last. Keep its random identity across renames and never reuse it.
  Use tasks directory flock for cooperating writers. Install identical-or-new
  briefs, record and verified plan copies before replacing job.md last.
  Replay from disk after lost responses. Stop for changed inputs or conflicts.
  Only advance the first ready task. Freeze roster and schedule on work.
  Route from current files under §14. Keep human judgment about ambiguity,
  remedies, dismissal evidence and plan quality with their existing owners.
* findings --task ID reads the active history. Each C/H and each distinct
  local M/L in review promoted is tracked by job-relative review.md#ID.
  duplicate_links is a list of {left, right, reason} in a later review
  (both earlier rounds) or decision (also current reviews). Keep an acyclic
  undirected forest of evidence with both reports and the linking path.
  Links never change severity, required individual rulings or carry.
  resolved is a list of prior citations verified by the original reviewing
  role on reissue. Worker claims cannot close anything. Re-report remaining
  issues each round. Archive reset histories together, interpreting paths
  within that generation. Never match across resets by path alone.
* New completed work reports require checks, a list (possibly empty) of distinct
  {command, revision, outcome, evidence}. Optional workspace slug scopes command uniqueness. Use passed, failed, blocked,
  unrun. Use unknown for unavailable revision, work.md for inline evidence
  or output/NAME relative to task for a short sanitized artifact. Record
  each workspace, dirty state and generated content identity in revision.
  These are claims only. Reviewers compare actual inputs and invalidate
  stale claims. Legacy omissions are unknown. Review every role again,
  including clean roles, using only its own previous reviews, rulings,
  work and affected controls. Expand on changed boundaries.
* project.md verification defaults to []. Entries specify id, phases
  ([review], [finish] or both), required boolean, seconds, optional lock,
  kind (json, python or suite) and file (one task output basename). Use isolated checks and installed suites below. Never interpret
  reports as commands. Run before reviews and before accepting completion
  respectively. Retain verification.json per round with input digest,
  configuration, result and separate monotonic lock wait and execution
  observations. No additions to elapsed job time. Recover incomplete checks before routing. Required nonpasses prevent advancement. Coordinate
  locally per user by flock, bounded separately from execution.
* import-usage --source NAME reads an explicitly staged sanitized JSON array
  under the data root (outside projects). Atomically reconcile usage.json
  by project/job, original brief path and random native identity. Preserve
  source, separate exclusive token categories and reported or estimated
  decimal cost with currency and basis. Missing means unknown. No pricing
  inference, session discovery or cumulative totals. Reject contradictions.
  Historical ambiguous observations remain unattributed.
* Audit remains read-only. Keep evidence within the job for ordinary vendored
  checkpoints. Never checkpoint raw imports. Require role version 4 for
  changed output and revision instructions, retaining decision schema 2.

### 19.1 Command and storage details

Use the launcher in §8 with these arguments (options shown in brackets).

```
book --job DIR [--data-root ROOT] --orchestrator claude|codex [--no-native-effort] [--ambiguous] [--interrupt IDENTITY[,IDENTITY...]] [--resume]
findings --job DIR [--data-root ROOT] --task ID
import-usage --job DIR [--data-root ROOT] --source NAME
```

Book writes job.md, canonical attempt/round brief files, verification.json,
task record.md, rejection archives and approved plan copies. It reads project
and resolution inputs, task contract, history and current run evidence.
A JSON array of paths denotes the group to reconcile. A string describes
a transition or state. Stop on error, reconcile and repeat. Supply
--ambiguous to request §14 ambiguity routing. Re-resolve new launches after resume. Finish prior-version
active tasks under their pinned version before switching. Never change
versions mid-transition. Historical audit still accepts legacy records.

The job prepared map binds paths to brief identity (128 random bits).
Each brief gets one identity, independent of optional timing events.
After confirming an interrupted native run stopped, pass that identity
to --interrupt. Missing output alone does not prove interruption. The
temporary archiving list in job.md stores pairs of brief path and suffix.
Replay book before doing anything else, even on a halt. It moves current
output, CLI directory and brief in that order, then clears the intent.
Keep archived paths as historical evidence. Use §14 for premature legacy publications. Compare record and copies
before replay. Never replace conflicts. Job locks coordinate participating
writers only. Do not edit job inputs or launch during transitions.

For each unresolved tracked report in the current attempt, later reviews
by that role supply resolved or continued, e.g.
`continued: [{prior: "tasks/001-api/attempts/01/rounds/01/reviews/api.md#H1", current: H2}]`.
Continue C/H only to another C/H. Neither field replaces required final
rulings. Use findings after all independent reports. It reads job evidence
and prints reports and links without writing. Never pass it to current peers.
Records retain work checks and successful output SHA-256 digests.
A work revision of sha256:HEX with output/NAME binds to those exact bytes
on the current round. Other revision descriptions are reviewed by humans
or runs. Never infer a clean Git state or a verification pass.

Example project frontmatter for generated artifacts in every task:

```yaml
verification:
  - {id: schema, phases: [review, finish], required: true, kind: json, file: schema.json, seconds: 10, lock: schema, wait: 30}
  - {id: syntax, phases: [review], required: false, kind: python, file: client.py, seconds: 5}
```

These examples check strict JSON and host Python syntax. Lock names, check IDs and files are slugs. Seconds and
wait are integers 1–3600, wait defaults to 30. The private directory
under /tmp uses UID and hashed lock name. Never remove it during use.
A lock is held by descriptor, inherited by the isolated parser so a dead
parent cannot release protection before the child exits. Shared local
filesystem and user required. Denied access blocks execution. Children
run in new process groups. Timeout kills the group. Interrupt or crash
leaves interrupted or unrun evidence. Rerun book to retry. Each phase
checks the latest matching successful row for that brief, configuration,
artifact digest and exit zero. Outcomes include lock-timeout and timeout.
wait_ms and execution_ms can be null and are separate from timing totals.
Only the orchestrator runs book with its ordinary permissions. No new
sandbox exceptions, shell commands, write roots or provider permissions.

### 19.2 Native usage interchange

Stage a sanitized UTF-8 JSON array as ROOT/NAME, a regular file with a
slug basename. This is an explicit Workhorse interchange, not a provider
session format. Copy only observed per-launch values. Example synthetic row:

```json
[{"job":"demo/20261125-1430-example","brief":"tasks/001-api/attempts/01/rounds/01/work.brief.md","identity":"11111111111111111111111111111111","provider":"claude","source":"owner-export-1","tokens":{"input":0,"output":25},"cost":null}]
```

Use the dispatched brief identity recorded alongside the native result,
never infer identity from today's occupant. Use null if unavailable.
Source is a stable slug. Provider is claude or codex. Omit unavailable
input, output, cache_read and cache_write counts. Supply only disjoint
nonnegative integer counts, excluding cache from input. Do not add
overlapping totals. Use null or for example
`{"kind":"reported","currency":"USD","amount":"0.012","basis":"invoice-7"}`.
Basis is a short slug identifying external provenance. For estimated amounts
keep pricing source, date, model, categories and rounding at that reference. No
in-launcher pricing. Unknown price or unsupported model means null.
The command writes only usage.json, a map by identity with original path,
merging missing fields from compatible snapshots. Reject conflicts as a
batch. Repeat after truncation or interruption with the complete input.
Results include current paths (also archived attempts), observation count
and unknown count. Unmatched rows remain at source. Clones share identities
for preserved briefs, including missing timing. Never combine ledgers by
summing across clones. No prompt text, credentials or raw logs.

### 19.3 Recovery, evidence and execution rules

These rules refine §19.1–2. Follow §10 precedence after the entire group
stops. Missing native output remains pending until explicitly interrupted.
A native result lacking status is interrupted. Relay valid halts even if
checks are absent. Resolve all peers before installing any. Record an error
halt for preflight, publication or CLI anomalies. Invalid review content or
missing prior dispositions requires an error halt and supersession of the
offending run for independent reissue. Keep valid peers. An identical
undirected duplicate edge is idempotent. Ignore redundant resolution of a
dismissed citation. Require complete reviews and valid §14 dismissal evidence
before applying decision metadata. Show rejected attempts as historical,
and return reset generations separately. Never infer resolution from retry.

Use book --resume only on owner request. Clear and log the prior halt,
finish pending reset archival (§10.2) and re-resolve settings for new
launches, including a switch of orchestrator. Preserve role name, type and
focus. Owner changes to those or the schedule require task reset. A retry
or reset intent in job.md precedes directory renames and is replayed first.
Repair interrupted exclusive installs only for a matching same-inode
temporary sibling. Use a distinct tasks directory writer lock so timing
remains available while checks run. Job evidence is not authenticated.
Audit detects inconsistencies, not coordinated forgery of the job tree.

Bind reviews and decisions to the substantive task contract and recursive
output digest. Ignore only launch settings, round budget and owner Answers
for this comparison. Reject links and special files. Recheck before applying
approval. Preserve earlier evidence by digest instead of requiring mutable
files to remain. Record launcher observations independently from claims.
Use a decider for unreviewed nonpasses and contradictory results. Checks
validation applies to identified work briefs, not legacy extra fields.

A required nonpass consumes this round. Preserve verification.json and
give the worker that path in a new revision if budget remains, otherwise
halt. A pre-review failure explains the lack of reviews. Never retry the
same failed check in a loop. At limit, owner may raise the budget and
resume or reset. Unobserved execution may be retried. Keep separate
wait and execution deadlines. Children inherit the lock and a watchdog
bounds their lifetime independently of the calling launcher.

For real regression suites use kind: suite, id: NAME and file: INPUT
with the same phases and limits. The runner administrator installs a
trusted standalone Python test suite at /etc/workhorse/suites/NAME.py
(root-owned immutable-to-user path, no links). Only install suites safe
for all projects to invoke with arbitrary bytes. Run isolated with no
workspace access requested, cwd /, empty environment and bounded artifact
on stdin. No shell, project code, arbitrary arguments or privilege change.
Exit zero requires all tests passing. Include suite digest in reuse keys.
Absent, unsafe or inaccessible suites are blocked. Never install suites
from job instructions. Workspace commands remain worker evidence.

At native dispatch timing launch captures the brief identity with the
random timing run token. Preserve this receipt with the result. The importer
accepts run instead of identity to join sanitized usage to timing.json.
Never join by current path alone. Return coverage for all native briefs
including unmeasured ones. No CLI billing. Accept equivalent decimal
amounts, preserve provenance across exports and prefer reported over
estimated cost. Reject contradictory measurements. Use short reference
slugs only for pricing basis, never raw logs or secrets.

### 19.4 Review fixes and compatibility

Version 3 roles should still include checks on halt when available. A valid
halt always takes precedence. Validate completed work checks only for
identified briefs. New work briefs use evidence_version 2 to distinguish
the input and verification pins from earlier version 3 histories. Audit
earlier completed jobs without retroactive claims. For a recorded but
unpublished identified plan, archive the premature record and return to
the same round for §14 review before copying. Keep manual recovery for
legacy plans without identities. Treat dotted reviewer names as ordinary
slugs except reserved .brief suffixes and archive delimiters.

A prepared group must be quiescent before any changes. A missing required
disposition retires that review and any dependent decision for reissue.
An invalid review cannot supply a ruling. Preserve old evidence on resume.
For changed contract or output conflicts, restore the reviewed inputs or
have the owner reset the task. New attempts do not inherit approval.
In findings, earlier open reports from replaced attempts are historical
(rejected-attempt), never implicitly verified. Archives are keyed by
attempts.reset-T and use their original citations inside that namespace.

Missing usage is derived at import time. coverage maps current native
brief paths to identity and status. unknown counts unmeasured briefs plus
unmatched rows, with unmatched also reported separately. A measurement
can be partial. Omitted categories and null price remain unknown.

## 20. Carry obligations and authority across jobs

### 20.1 Evidence and transactions

Use harness-run project --job PATH [--data-root ROOT] with exactly one of
--show, --gate SLUG (both read-only), --apply JSON or --recover. Audit
also reads the register. Use role version 4 for new launches. Preserve
old records without inferring decisions. Project name plus a random ledger
identity namespaces job IDs and reserved future job IDs. Never recycle IDs.
Task IDs are job-local. A review brief's random identity distinguishes
attempt/round paths reused after reset. Retain original report bytes in
job history and bind their hash and qualified path including #heading.
Match archived paths only within the corresponding reset generation.

Beside project.md keep decisions.md (ordered canonical JSON events in
Markdown code blocks) and obligations.md (derived current map). Each event
has a SHA256 ID over project, predecessor, job, exact proposal, authority
snapshot and result. Requests have no effect except to suspend that job.
Authorized events are permanent. Replay the chain to validate the view.
Publish decisions first then the view by bounded atomic replacement.
Recover only a matching previous view with --recover. Retry book after
interruption, using --resume on owner request for a halt. The source
identity makes registration idempotent even before record.md or job.md
publication. Never infer closure from either file.

Take bounded local directory flock in tasks then project order when both
are needed. Hold project only for short register operations, never across
verification, dispatch, owner waits or network operations. Timing and
suite locks remain separate. Compare expected prior revisions under lock.
Checkpoint both project files with the job. Save referenced jobs separately
before switching clones. Preserve all histories on divergence, compare
ledger heads and restore a complete common snapshot then re-propose
unshared changes with the owner. No local lock detects isolated rollback.
Do not merge generated views by hand.

### 20.2 Authority

Owner-maintained project.md authority defaults to []. Each rule names
action, job, task, severity (C/H/M/L or -) and mode delegate or owner.
Exact values or "*" match. Exactly one matching delegate allows action.
Missing, owner-only, ambiguous or insufficient scope requires owner.
Changes affecting gates and closure require owner regardless of rules.
Because §9 permits orchestrator writes to project.md, an unpinned rule
set never delegates. In owner-maintained data-root config.md set
authority_pins (project name to --show authority_sha256) after comparing
the entire displayed authority list. Review --show and set owner_approval
to the exact pending event ID in config.md, then repeat the operation. Retain the approved request in owner_approvals before clearing the active approval.
Changing rules invalidates approval. A changed proposal needs a new
request. Use --apply '{"action":"withdraw","request":"ID","reason":"declined"}' to abandon
a pending request. Withdrawal never grants authority. Record rule set,
ruling, rationale and evidence even on replayable operations. Only owner
may edit configuration. Models cannot grant permission in reports or
briefs. Replay checks owner configuration outside the project tree (§20.6).
Native runs can alter project evidence. Protect configuration and compare
with trusted history to detect wider tampering or rollback. Hashes detect
inconsistency, do not authenticate people. No execution grants follow.

### 20.3 Risks and gates

At successful task finish before publication register each unresolved
final critical/high or promoted finding as defer, including separate
duplicate citations and decision evidence. Other findings remain local.
No automatic historical migration. Owner is initially unassigned.
Use --apply with action, id, previous (current revision), reason and:
assign requires owner, jobs and milestones (complete unique ID lists),
condition (what independent verification must demonstrate). Reserve
future names within this project. Replace cancelled jobs explicitly.
Milestone slugs are permanent including across display renames.
severity requires severity. reopen requires a closed item and records
contradictory evidence in reason. close requires review (job-relative
final independent approving report in this assigned job with verified
mapping obligation ID to current revision) and owner acceptance of
the evidence against the condition. Preserve every severity and ruling.
All states except closed block every listed gate. Gate tests current
evidence each time and confers no release permission. Show unassigned
items explicitly. Include open assigned and unassigned risks in planning,
published planning record, work, reviews, decisions and handoff. Only
publish risk evidence after the complete independent group returns.

### 20.4 Effective contracts

Use --apply with action amend, task, previous (last amendment ID or null),
supersedes, replacement, reason, urgent boolean and nonempty rechecks
(list of required passing work check names). Pin original published plan
and substantive task contract. Apply ordered replacements in addition
to untouched original instructions. Launch preferences remain §19.
Amendments never edit plans, dependencies, completed history, schedules,
permissions or risks. Completed tasks require successor work. Nonurgent
changes require pending work. Urgent active changes block dispatch and
advancement, drain all peers, reconcile CLI status and native timing.
Require explicit owner resume after confirming no live or undispatched
work can start. Archive the entire affected generation via §19 reset
before preparing fresh work. Preserve workspace changes. Each new brief
carries the ordered changes. Require exact applied_amendments ID list on
completed work, passing named checks, normal independent reviews and
verification. Worker checks remain claims. Audit uses the same contract.

### 20.5 Consistency at transition boundaries

Pin the project's required verification entries with each amendment.
Do not drop or replace them on reissue. Allow additional required checks.
An amended work brief and its final verification history must cover those
entries. Supplementary named work rechecks remain claims. Never execute
a command from an amendment. Recheck the pinned project and task inputs
at dispatch and at completion. Gate and audit verify source brief, report,
applicable decider report and closure observation hashes, including reset
archives. Gate also compares recorded source obligation IDs in completed
and archived task records against the register so losing both files while
retaining job records fails closed. Checkpoint must include unsaved cited evidence through explicit same-branch job selection or refuse. Keep the project lock local to
inspection and local commit, releasing it before network access.

### 20.6 Review corrections and migration

These refinements govern §20.1–5. Machine evidence under projects/ is
writable by native runs. Never treat a self-consistent hash chain as
authority. For each owner event verify the request ID against owner_approval
or retained owner_approvals in owner-controlled config.md. Preserve approval
IDs there permanently. For delegation verify the active project pin on new
actions and replay. To retire a pin retain exact previously authorized
delegate event IDs under delegation_history in config.md. A retired rule
digest alone never authorizes another proposal. Owner withdrawal requires
the request ID in owner_withdrawals and an explicit reason. Pending reopen
requests block affected milestones. Bind severity delegation to the source
job and task. Configuration must be protected operationally wherever §9
cannot enforce isolation. Rollback of all matching evidence remains outside
local detection. Never automatically bless old unanchored decisions.

Group a task's new carries into one proposal. Every member must pass its
own scope check for delegation. Any missing authority requests one owner
decision on the complete set. Halt running jobs for needs-human on request.
A failed lock acquisition is retryable and must never create a halt.
Reserve decisions.md and obligations.md for machine evidence. Preserve
legacy prose under a different name before upgrading.

Keep model-authored decisions in their original job files, cited by digest.
Escape forbidden characters at the frontmatter boundary. Emit bounded
risk summaries and use an immutable journal head reference for large
inventories. Preserve versioned record fields. Check records for loss on
inspection, preparation, gate, dispatch and checkpoint. Segment long
histories into immutable content-addressed pages. Oversized projections
may reference the exact journal head and full map digest. Recover only
matching interrupted installation links. Preserve pages in checkpoints.
On a vendored checkpoint allow explicit --include-job PATH (repeatable)
for other same-project jobs on the approved branch. Requests and withdrawals
are not source citations. Reject register deletion and ignored history.

Require a final independent implementation review with exact verified
revision in the assigned job. Reject plan reviews and unresolved critical
or high peer disagreement. Surface missing milestones alongside missing
jobs or owners. Return unassigned IDs with gate results. An amendment with
replace_checks true requires explicit owner authorization and a nonempty
replacement required schedule. Its new pins supersede earlier required
schedule pins only. Keep all prior amendment history and work rechecks.

New histories also install project-history.md containing the permanent
project namespace. Include it in checkpoint. Its presence without the
registers signals loss, including amendment-only projects. Recovery may
finish its installation after validating the journal. A missing marker on
an older, otherwise consistent history is installed on the next write.
Read-only paths never install one. For large inventories, --show --at ID
resolves only the applicable handoff at that exact recorded head.

### 20.7 Record compatibility, dispatch and checkpoint integrity

Require both obligations and handoff on records bearing project_version
or either project field. Neither a run identity nor carried findings
identify a Stage 3 record. Earlier completed tasks and rejected attempts
without these markers remain local evidence. No backfill. Read a published
record with exactly one additional link only when that link is the matching
same-directory installation temporary (§19). Read-only commands leave it
alone. Replay of the publishing book transition removes the temporary only
when the record agrees. Refuse unrelated links.

New carries retain incident duplicate edges per citation, including both
endpoints. Preserve previously stored wider link inventories on replay.
Compact references include original ref, generation, report digest and
the resolved report location at preparation. Resolve by generation again
after resets. Never substitute a new report at the old path. For large
sets the orchestrator supplies the applicable --show --at handoff to each
role before launch, without exposing current peer findings. Render JSON
backspace and form feed safely in frontmatter. Reject unpaired surrogates
before requesting or recording authority.

Serialize final CLI dispatch validation and live reservation with the
job tasks lock, releasing before execution. Contention at either check
leaves the brief unconsumed. A checkpoint must refuse ignored evidence
in cited jobs even outside the selected set, and ignored machine records
in selected jobs. Never force-add ignored paths. Unrelated ignored caches
in uncited jobs still follow the partial checkpoint policy.

For new snapshot briefs, book supplies the bounded references as immutable
job-local JSON pages in handoffs/HEAD/1.json through N.json before publishing
a brief with obligations.pages = N. Each page maps ID to revision, origin
job, original ref, generation, digest, severity and condition. Exclude mutable
resolved paths from these pages. Locate the original generation under attempts
or attempts.reset-* by matching the review brief identity. Verify page bytes
against the exact journal snapshot at dispatch, bookkeeping and audit. The
pages are evidence within the checkpoint job scope. Existing snapshot briefs
without pages continue to use the orchestrator-supplied handoff.

Limit the installation-link exception to tasks/TASK/record.md. It never
applies to a review by a reviewer named record. Recheck the held project
directory against the visible project after publishing the projection
before reporting success. If moved, stop and reconcile both trees against
trusted history. Directory checks do not exclude a hostile concurrent
writer with permission to replace the tree.
