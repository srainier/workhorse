# Harness

A file-based harness for agent work. A large effort is broken into many small,
independent runs that can be paused, resumed and inspected, so no session grows a huge
context.

- An **orchestrator** only delegates. It never plans, reviews or does work. It is either a
  Claude Code session or a Codex session, and either can resume a job the other started.
- All work happens in **runs**, one agent each, on Claude or Codex, with a configurable
  model and effort. A run is a **native** subagent of the orchestrator or a **CLI** process
  (`claude -p` or `codex exec`) started by the launcher, `bin/harness-run`.
- By default, work is **reviewed by the other provider**.
- Runs communicate **only through files**. Everything is recorded.
- A job's **plan** is a DAG of **tasks**, written by a planner run and frozen once the job
  is running.
- Each task has a work run and optional **review** runs, which cycle for at most 3
  rounds, with a **decider** run for judgment calls and one retry after a rejection.

**Running inside an application repository?** [Vendor Workhorse](docs/vendoring.md)
with `bin/vendor-workhorse /path/to/repo my-project`. This keeps code and job history
together and uses native Claude Code subagents only. The requirements and setup below
cover standalone installations.

**Only have one subscription?** Set `review_provider: same` before your first job
([Providers](#providers-models-and-launch-method)), or the first review halts the job.

## Files

| Path | What it is |
|---|---|
| `docs/spec.md` | The specification. Authoritative. |
| `orchestrator.md` | Instructions for the orchestrating session. |
| `AGENTS.md`, `CLAUDE.md` | Entry points for sessions opened in this repository. |
| `bin/`, `lib/` | The launcher, `bin/harness-run`, and its modules. |
| `tests/` | The launcher's tests; `tests/real/` holds opt-in real-CLI checks. |
| `docs/runs.md` | What every run must know. |
| `docs/severity.md` | Review severities: critical, high, medium, low. |
| `docs/cli/` | Reference notes on the Claude and Codex CLIs, with what was tested. |
| `types/` | Built-in subagent types: `planner`, `plan-reviewer`, `worker`, `reviewer`, `decider`. |
| `templates/` | The format of every harness file, and the Codex rule (`codex-harness.rules`). |

Your own data (global context, your subagent types, projects and jobs) lives in the
**data root**, `~/.harness` by default, not in this repo.

## Requirements

- macOS.
- `git` and `python3` from the Apple Command Line Tools (`xcode-select --install`) or Xcode.
  The launcher uses Python 3.9 or later and only the standard library.
- Claude Code and/or the Codex CLI, logged in. Tested with Claude Code 2.1.332 and Codex CLI
  0.171.0-alpha.13.2. The ChatGPT app's Codex is not on `PATH`:
  `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`. (`-p` means "print"
  in Claude and "profile" in Codex.)

## Setup (once, in an ordinary terminal)

Do this yourself, not from inside an agent session. In every example, replace
`/Users/you/harness` with this checkout and `/Users/you` with your home directory.

### 1. Choose where things live

- The harness repo (this checkout), the data root and `~/.codex` must not be in a temporary
  directory (`/tmp`, `/var/folders`, `$TMPDIR`). The data root must not be inside the repo
  or inside a directory named `projects`.
- The data root, and **every directory above it** (your home directory included), must not
  be a git work tree. Inside one, both CLIs run `git` outside their sandbox at startup, which
  a sandboxed Codex session can exploit (see [Security](#security-notes-and-limits)). The
  launcher does not check this. This should print nothing (change the first line if your data
  root is elsewhere):

  ```bash
  d=$(cd ~ && pwd -P)/.harness
  while :; do [ -e "$d/.git" ] && echo "git work tree: $d"; [ "$d" = / ] && break; d=$(dirname "$d"); done
  ```

- Use paths made only of letters, digits and `_ . @ + -` in each part (no spaces) for the
  data root, the harness repo and workspaces.

### 2. Create the data root

```bash
/Users/you/harness/bin/harness-run init                                      # ~/.harness
# or: /Users/you/harness/bin/harness-run init --data-root /Users/you/my-harness
```

`init` creates what is missing and never overwrites: `config.md`, `context/`, `types/`,
`projects/_default/` and `projects/AGENTS.md` (the Codex entry point).

**An existing data root** (from an earlier harness version) gets only the missing files, so
its `config.md` is unchanged: add `clis` and `allowed_workspace_roots` yourself, and check
`harness_path`.

### 3. Configure `config.md`

```yaml
---
harness_path: /Users/you/harness
clis:
  claude: /Users/you/.local/bin/claude      # see: command -v claude
  codex: /Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex
allowed_workspace_roots:                    # where workspaces may be; unset or [] = none
  - /Users/you/src
defaults:
  model: sonnet
  effort: default
  max_rounds: 3
  max_attempts: 2
  # review_provider: same                   # uncomment if you only have one subscription
---
```

`clis` says where the CLIs are, for CLI runs: an absolute path, or `null` to look the CLI up
on `PATH`. **A Codex orchestrator needs both set**, because its rule turns `PATH` lookup
off. Set both whenever CLI work runs are used, so both installs are protected from them.
Name the program itself, or a wrapper script kept beside it. The launcher doesn't pass on
variables such as `CODEX_HOME` or `CLAUDE_CONFIG_DIR`; if a CLI needs one, point `clis` at a
wrapper that sets it. `harness_path` and `clis` are read only from `config.md`, and
orchestrators never edit that file.

`allowed_workspace_roots` lists the directories that may hold workspaces. A **CLI work run**
is refused unless every workspace it is given, and every git directory that comes with it, is
a listed directory or inside one; the [native Codex opt-in](#codex-work-runs) is checked the
same way. **If the list is missing or empty, every such run is refused.**

- List real directories as absolute paths (no `~`, no `..`, not a symlink). Keep the list
  narrow: it is what limits where a sandboxed Codex orchestrator can send a work run.
- For a linked git worktree, list the main repository too (or a directory containing both).
  For a `sqlite` file, the file's directory must be inside the list.
- It adds to the [refused locations](#workspaces-the-launcher-refuses) and lifts none.
- It is read only from `config.md`. Review and decide runs, runs without workspaces and
  native Claude work runs are not affected by it.

### 4. Pick the Python interpreter

`start` and `run` are always typed as `<python3> -I <harness>/bin/harness-run ...`, where
`<python3>` is a **real interpreter**, never `/usr/bin/python3` or `env`. Those are shims
that follow a cache in your temporary directory, which a sandboxed session can change. Find
yours by listing the files (not with `which` or `xcrun`, which read the same cache), and use
the first that exists:

```bash
ls /Library/Developer/CommandLineTools/usr/bin/python3 \
   /Applications/Xcode.app/Contents/Developer/usr/bin/python3
```

The examples below use the first. The Codex orchestrator learns this path from the rule you
install; a Claude Code orchestrator from your start prompt.

## Providers, models and launch method

Settings go in `defaults` in `config.md` (all jobs) or in a project's `project.md`, and some
in types, tasks and reviewer entries. Details and precedence: `docs/spec.md` §7.

| Field | Values | Meaning |
|---|---|---|
| `provider` | `claude`, `codex`, `orchestrator` (default) | Who does work and decide runs |
| `review_provider` | `other` (default), `same`, `claude`, `codex` | Who reviews; `other` and `same` are relative to who did the work |
| `launch` | `auto` (default), `native`, `cli` | Subagent of the orchestrator, or CLI process |
| `model`, `effort` | e.g. `opus`, `gpt-6.1-sol`, `high`, `default` | A flat model is used only for its own provider |
| `claude`, `codex` | `{model: ..., effort: ...}` | Per-provider values; they win over flat ones at the same level |

- "Codex with its default model" is just `provider: codex`. `default` passes nothing to the
  CLI, which then uses its own default (not the model in your CLI settings).
- A run for the provider that isn't the orchestrator's is always a CLI run.
- **Turn cross-provider review off** (needed with only one subscription):
  `review_provider: same` in `config.md` `defaults` (everywhere), in a `project.md`
  `defaults` (one project) or on a task; or `provider: same` on one reviewer. This applies
  to the plan review too.
- To choose for one job, say so when you start it, for example "plan with Codex" or "review
  the plan with the same provider".
- **Only CLI runs are sandboxed per run.** Under the default `review_provider: other`, a
  review is a CLI run when the work ran on the orchestrator's provider. When the work ran on
  the other provider, the review (then on the orchestrator's provider) is native and
  unenforced. With `review_provider: same` (and `launch: auto`) it is the other way round:
  the review of work done on the orchestrator's provider, which with one subscription is
  every review, is native and unenforced. Decide runs are native by default. Set
  `launch: cli` to enforce it.

## Orchestrating from Claude Code

**Status** (Claude Code 2.1.332): tried **headless only** (`claude -p --output-format
stream-json --verbose` plus the flags below) with these settings: a new job, a halt on a CLI
failure, a resume in a new session, and a round with a CLI and a native review in parallel.
That resume also had the optional workspace `Read` rule (see the notes).
**Untested:** an interactive session, the Bash sandbox settings, and whether the `deny`
rules hold.

Save this as `/Users/you/.harness/claude-orchestrator.json` (outside `projects/`). In `Read`
and `Edit` rules, `//` starts an absolute path.

```json
{
  "permissions": {
    "allow": [
      "Read(//Users/you/harness/**)",
      "Read(//Users/you/.harness/**)",
      "Edit(//Users/you/.harness/projects/**)",
      "Bash(/Users/you/harness/bin/harness-run resolve --data-root /Users/you/.harness *)",
      "Bash(/Users/you/harness/bin/harness-run timing --data-root /Users/you/.harness --job /Users/you/.harness/projects/*)",
      "Bash(/Users/you/harness/bin/harness-run review-route --job /Users/you/.harness/projects/*)",
      "Bash(/Users/you/harness/bin/harness-run audit --job /Users/you/.harness/projects/*)",
      "Bash(/Users/you/harness/bin/harness-run wait *)",
      "Bash(/Users/you/harness/bin/harness-run status *)",
      "Bash(/Library/Developer/CommandLineTools/usr/bin/python3 -I /Users/you/harness/bin/harness-run start --data-root /Users/you/.harness *)",
      "Bash(/Library/Developer/CommandLineTools/usr/bin/python3 -I /Users/you/harness/bin/harness-run run --data-root /Users/you/.harness *)",
      "Bash(git -C /Users/you/harness rev-parse --short HEAD)",
      "Bash(git -C /Users/you/harness status --porcelain)"
    ],
    "deny": [
      "Edit(//Users/you/harness/**)",
      "Edit(//Users/you/.harness/config.md)",
      "Edit(//Users/you/.harness/claude-orchestrator.json)"
    ]
  }
}
```

Start:

```bash
cd /Users/you/.harness/projects
claude --model sonnet --permission-mode acceptEdits \
  --settings /Users/you/.harness/claude-orchestrator.json
```

If the data root isn't `~/.harness`, change the paths above and in the prompts below (you
can also put `HARNESS_HOME=/Users/you/my-harness` in front of `claude`). Keep the data root
in the prompts: under these settings the session isn't allowed to read that variable
without asking you.

For a **new job**, say:

> Read `/Users/you/harness/orchestrator.md` and act as the orchestrator. Use
> `/Library/Developer/CommandLineTools/usr/bin/python3` as `<python3>` and
> `/Users/you/.harness` as the data root. Start a new job in project `_default`:
> <your request>

To **resume** (also a job a Codex session started; close that session first):

> Read `/Users/you/harness/orchestrator.md` and act as the orchestrator. Use
> `/Library/Developer/CommandLineTools/usr/bin/python3` as `<python3>` and
> `/Users/you/.harness` as the data root. Resume job `<job-id>` in project `<project>`.

Notes:

- Starting in `projects/` with `acceptEdits` lets the session change files there (file edits
  and commands such as `mkdir`, `mv` and `cp`) and asks for most other things. This is **not
  a sandbox**: anything you approve, or that your own `~/.claude/settings.json` allows, runs
  with your full access. A Claude Code orchestrator is not held away from the launcher or
  `config.md` the way the Codex setup is; the `deny` rules cover its file tools, not every
  shell command.
- **Native work runs** are subagents with this session's permissions, so they ask before
  changing a workspace unless you grant it (`permissions.additionalDirectories` and an
  `Edit(//<workspace>/**)` rule, which grant the orchestrator too). Or set `launch: cli`,
  which gives each run its own sandbox.
- **Native runs reading workspaces.** The settings above give no access to workspaces, so a
  native run (planner, plan review, native review) that reads one or runs `git` there needs
  your approval. A headless session (`claude -p`) can't ask: the call is refused and the run
  goes on without it. To let the session read a workspace, add
  `"Read(//Users/you/project/**)"` to `allow` (read access for the orchestrator and every
  native run). That does not allow `git`. **Don't** add rules such as
  `Bash(git -C /Users/you/project diff *)`: they also allow `git diff --output=<file>`,
  which writes files outside the workspace (tested). For a review that must see the diff
  without asking you, set `launch: cli`. Headless, with the `Read` rule, a native review
  could read the files but not run `git`, and said so in its review.
- **Bash sandbox on** (`/sandbox`, or `sandbox.enabled`): **untested; treat it as
  unsupported.** Seatbelt sandboxes don't nest, so a CLI run launched from inside it is
  likely to fail. If you try, add this key beside `permissions`, so that `start` and `run`
  leave the sandbox and Claude can't retry other commands outside it:

  ```json
  "sandbox": {
    "enabled": true,
    "allowUnsandboxedCommands": false,
    "excludedCommands": [
      "/Library/Developer/CommandLineTools/usr/bin/python3 -I /Users/you/harness/bin/harness-run start --data-root /Users/you/.harness *",
      "/Library/Developer/CommandLineTools/usr/bin/python3 -I /Users/you/harness/bin/harness-run run --data-root /Users/you/.harness *"
    ]
  }
  ```

  Native work runs share that sandbox and can't write workspaces outside it.

## Orchestrating from Codex

A Codex orchestrator runs in Codex's `workspace-write` sandbox with `<data root>/projects`
as its working directory, so it can write job files but not the launcher, its libraries or
`config.md` (for what the runs it starts can do, see
[Security](#security-notes-and-limits)). Only the launcher's `start` and `run` leave the
sandbox, through a rule you install. **Don't start it anywhere else**, in particular not in
this repository.

**Status** (Codex 0.171.0-alpha.13.2, no model calls): the writable paths and
`check-sandbox` were tested with `codex sandbox` and the rule's matching with
`codex execpolicy check`. Live `codex exec` and interactive sessions, driven by a local
stand-in for the model with a scratch Codex home, ran `start` and `run` outside the sandbox
through the rule, kept other forms sandboxed, and prompted for another escalation.
**Untested:** a session with a real model and your own Codex config, and a whole job
orchestrated from Codex. Do the checks in step 4.

Also check your [zsh startup files](#startup-files-of-a-codex-orchestrators-escalated-commands):
what they load runs outside the sandbox with every `start` and `run`.

### 1. Remove other allow rules

The orchestrator loads **every** rule under `~/.codex/rules/`. An `allow` rule runs its
command outside the sandbox without asking, in whatever directory the session chooses. A
rule for `git push`, `make`, `npm`, `python3` and the like therefore lets the session run
its own code outside the sandbox: in a test, an `allow` rule for one `git push` command ran
a hook, unsandboxed, from a repository the session had made under `projects/`. Look, and
remove or move away **every `allow` rule except the harness's**.
Codex adds rules when you answer "Yes, and don't ask again", so look again before each
orchestrator session if you also use Codex for other things.

```bash
cat ~/.codex/rules/*.rules 2>/dev/null
```

### 2. Install the harness rule

```bash
H=/Users/you/harness                      # exactly harness_path in config.md
D=/Users/you/.harness                     # data root without symlinks: cd into it, run pwd -P
P=/Library/Developer/CommandLineTools/usr/bin/python3        # Setup step 4
mkdir -p ~/.codex/rules
sed -e "s|<python3>|$P|g" -e "s|<harness>|$H|g" -e "s|<data root>|$D|g" \
  "$H/templates/codex-harness.rules" > ~/.codex/rules/harness.rules
```

Check it. The first command must print `"decision":"allow"`, the second
`"matchedRules":[]`:

```bash
CODEX=/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex
$CODEX execpolicy check --rules ~/.codex/rules/harness.rules -- "$P" -I "$H/bin/harness-run" start --data-root "$D" --no-path-lookup
$CODEX execpolicy check --rules ~/.codex/rules/harness.rules -- "$P" -I "$H/bin/harness-run" resolve --data-root "$D" --no-path-lookup
```

The orchestrator reads the interpreter and paths from this installed file. Never put the rule
in a project's `.codex/` directory. Install it again if the repo, the data root or the
interpreter moves.

### 3. Start

**Trust:** keep the data root, `projects/` and everything below them **untrusted** in Codex.
If Codex asks whether to trust the folder, **don't trust it**; choose to open it restricted.
`~/.codex/config.toml` must have no `[projects."..."]` entry with `trust_level = "trusted"`
for the data root, anything inside it or a directory above it:

```bash
grep -A1 '^\[projects\.' ~/.codex/config.toml
```

**MCP servers:** every server in your Codex config must be switched off by name, one `-c`
each (an empty `mcp_servers={}` removes nothing). List the names, and check again after
adding a server:

```bash
CODEX=/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex
sed -n 's/^\[mcp_servers\.\([^].]*\)\]$/\1/p' ~/.codex/config.toml
$CODEX mcp list      # cross-check: sed misses quoted or inline definitions
```

**Start command.** Replace the two `mcp_servers` lines with one for each of your names
(remove them if you have none). Keep the `codex_tui` line as it is:

```bash
cd /Users/you/.harness/projects
/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex \
  --no-daemon \
  -s workspace-write -a on-request \
  -c 'sandbox_workspace_write.writable_roots=[]' \
  -c 'sandbox_workspace_write.network_access=false' \
  -c 'approvals_reviewer="user"' \
  -c 'web_search="disabled"' \
  --disable plugins --disable apps --disable hooks \
  -c mcp_servers.node_repl.enabled=false \
  -c mcp_servers.computer-use.enabled=false \
  -c 'mcp_servers.codex_tui={command="/usr/bin/false",enabled=false}' \
  -C /Users/you/.harness/projects
```

| Setting | Why |
|---|---|
| `-s workspace-write`, `-C .../projects` | Writes only in `projects/` and temporary directories |
| `writable_roots=[]`, `network_access=false` | Override extra writable roots and network access from your config (and a permission profile there) |
| `-a on-request`, `approvals_reviewer="user"` | Anything else outside the sandbox needs **your** approval, not an automatic reviewer's |
| `--disable plugins`, `--disable apps`, `mcp_servers.<your ids>` | No plugin, app or MCP tools |
| `mcp_servers.codex_tui=...` | Removes the interactive session's built-in task and worktree tools (`create_thread`, `send_message_to_thread`, `create_worktree`, ...), which Codex itself carries out, outside the shell sandbox. The entry's command is never run |
| `--disable hooks`, `web_search="disabled"` | The orchestrator needs neither |
| `--no-daemon` | Don't use Codex's shared background server |

Don't add `--add-dir`, `--approve-for-me`, `--search` or a profile, and never any
`--dangerously-*` flag or `danger-full-access`. Use this full command to resume too, not
`codex resume` of an old session.

For a **new job**, say:

> Start a new job in project `_default`: <your request>

To **resume** (also a job a Claude Code session started; close that session first):

> Resume job `<job-id>` in project `<project>`.

`projects/AGENTS.md` tells the session to follow `orchestrator.md`. The session can edit that
file, so it is safer to name the instructions yourself: start either message with "Read
`/Users/you/harness/orchestrator.md` and act as the orchestrator."

### 4. While it runs

- At every start the orchestrator runs `harness-run check-sandbox`. If it fails, it changes
  nothing: quit and restart with the command above. (It can't detect trust settings, other
  rules or approval settings.)
- **Approval prompts.** `start` and `run` should run **without** a prompt. Read any other
  prompt carefully and decline anything that would run outside the sandbox or widen
  permissions. **Never choose "don't ask again"** or accept a suggested rule: it is saved
  for every later session.
- **In your first session, check:**
  - `/status` shows `Permissions: Workspace (Ask approval)` and the `projects` directory;
  - `/mcp` shows `codex_tui` disabled with 0 tools and no other server connected, and the
    session, asked to list its tools, names none that starts with `mcp__`;
  - the first `start` runs without a prompt;
  - asked to run `/usr/bin/id` outside the sandbox, Codex prompts you (decline).
- If `start` prompts or fails, or its runs show `interrupted` right away, the live behavior
  differs from what is described here. Don't approve a broader rule. Ask the orchestrator to
  use `run` (for killed background runs), or orchestrate from Claude Code.

### Codex work runs

A Codex work run on a task with workspaces is a **CLI run by default**, with its own
sandbox: write access only to its job files and those workspaces.

**Opt-in: `launch: native`** (in `defaults`, a type or a task) makes it a subagent that
shares the orchestrator's sandbox. It works only for workspaces of kind `folder`, `sqlite`
or `other`, inside `allowed_workspace_roots`. **Git workspaces are not supported** (the
sandbox keeps `.git` read-only; don't work around that by adding a git directory). In the
start command, list the workspace directories (for `sqlite`, the file's parent directory)
instead of the empty list:

```bash
  -c 'sandbox_workspace_write.writable_roots=["/Users/you/documents-workspace"]' \
```

**Warning:** this lets the orchestrator itself, and every native run in the session, write
those directories (including hooks of any repository nested in them), not just one task's
run. Add only directories that pass the
[refused-location rules](#workspaces-the-launcher-refuses). Nothing checks all of those
rules for you here: `check-sandbox` catches access to the launcher, `config.md` and
`~/.codex`, and that each `--writable` directory is writable and inside
`allowed_workspace_roots`. It checks nothing about other directories you add to the start
command. Run it before using the setup (the orchestrator also runs it before each such run,
and halts if it fails):

```bash
CODEX=/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex
cd /Users/you/.harness/projects
$CODEX sandbox -c 'sandbox_mode="workspace-write"' \
  -c 'sandbox_workspace_write.writable_roots=["/Users/you/documents-workspace"]' -- \
  /Users/you/harness/bin/harness-run check-sandbox --data-root /Users/you/.harness \
  --writable /Users/you/documents-workspace
```

(The plan's fallback of refusing Codex CLI work runs, D4, is **not** in effect: they are
supported.)

## Progress

While CLI runs are going, the orchestrator calls `harness-run wait` repeatedly and tells you
each running run's latest activity. To look yourself, give brief paths:

```bash
/Users/you/harness/bin/harness-run status /Users/you/.harness/projects/<project>/jobs/<job-id>/tasks/<task>/attempts/01/rounds/01/work.brief.md
```

Each CLI run keeps its exact command, prompt, event log (`events.jsonl`), stderr and
`status.json` in `<name>.cli/` beside its brief. Activity is for display only. You can't type
into a running CLI run.

A sleeping Mac pauses runs and the orchestrator alike. For an unattended job, keep it awake,
for example with `caffeinate -i` in another terminal.

## Audit a job

Run `bin/harness-run audit --job /path/to/job` on a stable snapshot. It compares
job state, terminal task records, run briefs and carried finding headings. It prints
job-relative discrepancies and exits 1, or exits 0 silently when clean. It never
repairs files. Only set `plan_imported: true` in job.md for an imported plan with
no planning history.

On upgrade, check the actual type files selected by `resolve` against
[the review rules](docs/spec.md#rules-after-each-round), including project overrides.
In vendored projects move model-only overrides to `role_models` in project.md.
After reconciling each override with §14, set integer `review_rules_version: 4`
in its frontmatter. Resolve rejects stale or missing declarations. Keep existing
job records intact.

## Halts and resuming

A job is the folder `<data root>/projects/<project>/jobs/<job-id>/`. One that stops has
`status: halted` in its `job.md`, and the orchestrator tells you why. To resume, use the
prompt for [Claude Code](#orchestrating-from-claude-code) or [Codex](#3-start).
Nothing starts again until you ask it to resume (from either runtime; only one orchestrator
session per job).

**A CLI failure** halts with the provider, a category, a message and the log path. Nothing
is retried, and the provider is never switched for you. Fix the cause, then ask to resume.

| Category | Usual fix |
|---|---|
| `missing-binary` | Set or correct `clis` in `config.md` |
| `not-logged-in` | Log in to that CLI |
| `usage-limit` | Wait, or change `provider` / `review_provider` |
| `bad-request` | Correct the model or effort |
| `refused` | Read the message (often `allowed_workspace_roots` in [`config.md`](#3-configure-configmd), a [workspace location](#workspaces-the-launcher-refuses), or [Claude's temp directory](#claude-temp-directory)) |
| `invalid-output`, `crash`, `launch-error` | Read `events.jsonl` and `stderr.log` in `<name>.cli.superseded-failed-<time>/`. "Stopped by signal" soon after the start means your runtime killed it: ask the orchestrator to use `run` |

**A `needs-human` halt** means a run has a question. The orchestrator relays it. Write your
answer under `## Answers` in that task's `task.md`, then ask to resume.

While halted you may change settings or [amend instructions](docs/project.md) without editing the approved plan, or reset a task by setting it `pending` in `job.md`. A resume
runs the halted steps again with the new settings. A rejected task stays rejected until you
reset it.

## Workspaces the launcher refuses

A CLI work run is refused if a workspace (or its git directory) is not inside a directory
listed in [`allowed_workspace_roots`](#3-configure-configmd), which includes every workspace
when the list is missing or empty. Even inside a listed directory, a CLI run is refused if a
workspace (or its git directory):

- is or contains your home directory;
- is, contains or lies inside the harness repo or its git directory, `~/.claude` or
  `~/.codex`, or the data root;
- is in a hidden directory directly under home, in `~/Library`, or in or around a temporary
  directory;
- contains a CLI or the launcher's Python, overlaps either's install directory, or contains
  a `PATH` directory searched for a CLI;
- is itself a git directory or bare repository, or is a `git` workspace whose `.git` is
  missing or broken;
- has characters other than letters, digits and `_ . @ + -` in a part of its path.

The message names the rule. Move the workspace, or clone it somewhere allowed, and update
`project.md`.

**Developing the harness with itself:** a linked **worktree of the running harness checkout**
is refused, because its git directory holds that checkout's hooks and config. Use a separate
clone (`git clone`), or let a Claude Code orchestrator do the work with native Claude work
runs (`provider: claude`, `launch: native`).

## Security notes and limits

CLI review and decide runs can't change workspaces. CLI work runs can write their own job
files and their task's workspaces, with network off. Neither is complete containment
(`docs/spec.md` §9).

- **A sandboxed Codex orchestrator can write everything under `projects/`** (all jobs,
  `project.md`, task files, briefs) and temporary directories. So through the allowed `start`
  command it can point a CLI work run at **any workspace inside `allowed_workspace_roots` that
  the refusals allow**, including one holding files you later execute (for example, if you
  list them, `~/bin`, a user-writable `/opt/homebrew/bin`, or a repository with its own
  `.envrc` or `.claude/settings.json`). Its own sandbox keeps it from writing the launcher, `config.md` or `~/.codex`, as long as the harness rule is the
  only `allow` rule and you approve no other escalation. Claude runs it starts need the
  extra protection [below](#claude-temp-directory), which has a gap. Check `project.md`
  workspaces you didn't write. There are no folder protections beyond that list and the
  refusals.
- **It can read your files** (the sandbox limits writing, not reading) and, through runs it
  starts, send what it puts in job files to a model provider.
- **Git hooks and config.** A work run needs the git directory to commit. `hooks`, `config`
  and the files that redirect them are protected, but the rest of `.git` is writable, as are
  nested repositories and submodules. Treat `git` run later in such a workspace, outside a
  sandbox, as running code the run wrote; inspect `.git` first.
- **Native runs are not sandboxed per run.** They have the orchestrator's permissions and
  their limits are instructions; a native review could change what it reviews.
- **`projects/AGENTS.md` is instructions, not a boundary.** The session can edit it, and can
  create `.codex/` or `AGENTS.md` files in subdirectories of `projects/`. Never trust those
  directories and never start Codex below `projects/`.
- **Temporary directories** are writable to a Codex orchestrator, including the cache that
  `/usr/bin/python3` and `/usr/bin/git` follow. So during or after such a session, anything
  you run outside a sandbox through those shims may run a program the session chose. The
  harness rule avoids this by naming the real interpreter. It remains for your own commands,
  for shim calls in `~/.zshenv` or `~/.zprofile` (read by the login shell of each escalated
  command), for a data root inside a git work tree, and possibly for programs a launched CLI
  runs itself. Adding `-c sandbox_workspace_write.exclude_tmpdir_env_var=true -c
  sandbox_workspace_write.exclude_slash_tmp=true` to the start command stops the session
  writing temporary directories (tried with `codex sandbox` only). Then shell
  here-documents and `mktemp` fail, and sandboxed `git` and `python3` print warnings, so it
  isn't part of the standard command.
- **Claude CLI runs** can write `/tmp/claude-<uid>`, and their shell reads `~/.zshrc`.

### Claude temp directory

A Codex orchestrator can write `/tmp`, so it could try to swap `/tmp/claude-<uid>` for a
link, to make a Claude run it starts (it writes the brief) writable wherever the link points.
Tested with Claude Code 2.1.332 and a scratch stand-in for that directory:

- **Checks.** Claude itself refused to start on a link planted beforehand. The launcher also
  refuses a Claude run if the path is a link, not a directory, not yours or not mode 0700,
  and checks again just before starting Claude. If you see that refusal, close your Claude
  sessions, find out what changed it, then remove it.
- **The checks can be beaten.** A link swapped in after Claude had started, while it waited
  for its prompt, **did** let the run write the link's target. A swap between two commands
  of a run made Claude refuse further commands (one test). Don't rely on the winning window
  being hard to hit: the denied paths below are what holds.
- **Denied in every Claude CLI run, swap or not:** the harness repo and its git directory,
  `config.md`, the data root's `context/`, `types/` and (except in work runs) `projects/`,
  `~/.claude`, `~/.claude.json`, `~/.codex`, `~/Library`, `~/.config`, `~/.ssh`, `~/.local`,
  `~/.gitconfig`, the zsh and bash startup files, and the CLI and Python installs
  (full list: `docs/spec.md` §9.2). In the swap test, writing, creating and renaming
  stand-ins for the harness, `config.md`, `~/.codex`, `~/.claude` and shell startup files
  were all refused.
- **No new git work tree around runs:** every Claude CLI run is also denied `.git` in its
  run directory, in `runtime/`, in the data root and every directory above it, and in your
  home directory, plus `.git` and `.codex` in `projects/`. A run that could not be given
  these denies is refused. The swap test showed a `.git` could not be made at the stand-in
  locations. Without this, a winning swap could set up the
  [git work tree](#1-choose-where-things-live) that lets code run outside every sandbox.
- **Still open if a swap wins:** everything else you own, such as other repositories,
  `~/bin`, a user-writable `/opt/homebrew`, other hidden folders (`~/.cargo`, `~/.nvm`),
  files that links inside the denied folders point to, and other runs' files under
  `runtime/` (a `.git` inside another run's directory included). It can also add files at
  the top of the data root and above, including the pieces of a bare git repository
  (`HEAD`, `objects/`, `refs/`). Neither CLI started `git` for that shape in one test
  each, and most `git` calls they made in the other test layout told `git` to ignore such
  repositories (`safe.bareRepository=explicit`; Claude's `git remote` calls did not). A
  `git` command you run from below with default settings would find it. Code you run from
  there later runs as you and could change the harness. This includes what your zsh
  startup files load: see the next section.
- **Not tested:** a swap of the real `/tmp/claude-<uid>`, how hard a swap is to time
  against a run the launcher starts (its prompt arrives at once), and links planted inside
  the directory. These denies don't cover a run's own `work/` directory. Claude Code
  refused to write `work/.git/config` there on its own; other ways of making a repository
  in it, and whether a CLI later runs `git` there outside its sandbox, are untested.
- **To remove the route,** stop the Codex orchestrator writing temporary directories with
  the two `exclude_*` flags under "Temporary directories" above.

### Startup files of a Codex orchestrator's escalated commands

Codex runs each escalated `start` and `run` through `zsh -lc`, outside the sandbox, which
reads `~/.zshenv`, `~/.zprofile` and `~/.zlogin`. Anything those files **source or run** from
a place you own, such as `eval "$(/opt/homebrew/bin/brew shellenv)"`, `~/.cargo/env` or an
nvm script, then runs unsandboxed at the next `start`. A CLI work run pointed at that folder
(for example `/opt/homebrew`), or a Claude run that wins the swap above, could rewrite it.
Keep those three files absent, or let them load only files owned by root.

## Tests

From the repository root. These use stand-in CLIs and no model usage:

```bash
/usr/bin/python3 -m unittest discover -s tests
```

The suite runs on macOS and Linux. Some tests skip, each with its reason (`-v` shows them):
the `sandbox-exec` checks outside macOS, the live-worktree checks unless this checkout is a
linked worktree, and, as root, the checks that need file permissions to restrict the user.
Run it as a normal user to cover those.

Opt-in checks against the **real** CLIs use your model usage. Run them in an ordinary
terminal:

```bash
/usr/bin/python3 -I tests/real/claude_review_sandbox.py     # the Claude review sandbox blocks writes
/usr/bin/python3 -I tests/real/confirm_commands.py --out ~/harness-real-check claude-review
```

`claude_review_sandbox.py` is the check of the sandbox itself. In `claude-review` the model
may decline the test write; "the workspace write was attempted" and the output check can
then report `FAIL`, which says nothing about the sandbox. `confirm_commands.py` describes
its other scenarios.

Don't run `check-sandbox` outside `codex sandbox`: wherever it can write, it creates (and
removes) probe files, also in `~/.codex` and the repo's git directory.

## Versioning

Each job records the harness commit it was created under (`harness_version` in `job.md`),
so commit changes to the harness before starting jobs that should use them.

## Plan checks and runner timing

Review version 4 overrides against §14 again on upgrade, including the
[planning exercise](docs/planning-acceptance.md) and individual limit rulings.
The orchestrator supplies planning checks even to custom roles. A version
declaration cannot establish that a role follows its instructions.

Use `bin/harness-run timing --data-root ROOT --job DIR show` for totals.
Add `--detail` for intervals and events. Use `probe` instead of `show`
inside the actual sandbox before relying on durations. On macOS also check
`/usr/sbin/sysctl -n kern.bootsessionuuid` there. If blocked, leave durations
unknown and continue the job. Never expand sandbox privileges for timing.

Dispatch-to-observation includes notification latency. Active time counts
supervisor process bounds for CLI runs and estimates promptly observed
native runs (up to 60 seconds). Longer native runs, suspected suspend and
unexplained gaps stay unknown. Unmeasured intervals have null durations
and a separate count. Aggregate includes overlapping reviews. Waiting
and paused time require explicit matched observations. See spec §13.
Keep legacy records. Upgrade overrides to version 4 after reconciling
their instructions, including structured rulings and cited counterevidence.

### Stage 2 operations

Use [spec §19](docs/spec.md#19-stage-two-mechanical-operations) for the
book, findings and import-usage commands, project verification examples
and replay rules. Upgrade project and user overrides from role version 2
to 3 by incorporating checks, independent reissue and citation rules from
the corresponding built-in types. Retain version 2 decision and timing
formats. Finish active old tasks before upgrading. No historical backfill.

#### Recovery and installed suites

Use `book --resume` after the owner requests resume. A required check failure
leads to another work round, or a blocked halt at the limit. A malformed
review is archived for reissue. Change launch preferences while halted.
Changing the roster, focus or verification schedule requires an owner reset.
Keep original outputs intact for audit.

A project can schedule a test suite that the runner administrator has
installed for use with untrusted artifact bytes. Example project setting:

```yaml
verification:
  - {id: api-contract, kind: suite, file: api.json, phases: [review], required: true, lock: contract, wait: 60, seconds: 120}
```

The administrator supplies a root-owned, non-user-writable
`/etc/workhorse/suites/api-contract.py` with similarly protected directories.
This example uses only the Python standard library.

```python
import json
import sys
import unittest

payload = json.load(sys.stdin)

class Contract(unittest.TestCase):
    def test_unit(self):
        self.assertEqual(payload["unit"], "ms")

    def test_latency(self):
        self.assertGreaterEqual(payload["latency"], 0)

unittest.main()
```

Only install trusted, noninteractive suites that accept bounded stdin,
need no workspace access, leave no background processes and exit nonzero
on failure. The suite runs as the calling user in the existing sandbox.
It gets an empty environment, no shell and no new permissions. Denied
access produces a blocked observation. The launcher never installs tests.

For native usage, capture the run token returned by `timing launch` at
dispatch. In the sanitized export use `"run": "<token>"` instead of
`identity` to join that observation, retaining the original brief path.
See [the interchange](docs/spec.md#192-native-usage-interchange) for
fields and unknown coverage. Never reconstruct the token from a reused path.

### Project decisions, obligations and plan changes

See the [project command guide](docs/project.md) for setup, JSON examples,
migration and recovery. Inspect with `bin/harness-run project --job DIR
--data-root ROOT --show`. Use --gate SLUG before milestone acceptance.
The owner pins reviewed rules in config.md. Never edit decisions.md,
obligations.md or an approved plan. Use role version 4.
