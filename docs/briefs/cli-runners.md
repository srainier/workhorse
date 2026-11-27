# Brief: CLI runners and a provider-neutral harness

November 27, 2026

## Why

1. Both Claude and Codex subscriptions are available. Using both lets work continue when
   one runs low.
2. A different model reviewing the building agent's work catches more. This is the primary
   use case, for both code reviews and plan reviews.

## What to build

### R1. Co-equal orchestrators

A Claude Code session or a Codex session can orchestrate any job, including resuming a job
the other one started.

- `orchestrator.md`, the spec and the run instructions contain nothing that only works in
  one of the two. Where behavior differs, both are described.
- Each has a discoverable entry point (Codex reads `AGENTS.md`) and a README section with
  how to start, plus any sandbox or approval setup it needs.

### R2. Two ways to launch a run

A run is launched either as a **native** subagent of the orchestrator or as a **CLI**
process (`claude -p` or `codex exec`).

- A run for a provider other than the orchestrator's is always CLI.
- A run for the orchestrator's own provider is native by default, and can be set to CLI.
- Native is only allowed if the orchestrating runtime can honor the run's resolved model
  and effort; otherwise the run is CLI.
- All run kinds (`work`, `review`, `decide`, including planning) work both ways, on both
  providers.
- The choice can be set at the same levels as model and effort (config, project, type,
  task, reviewer).

### R3. Models and effort across providers

Today `model` values are Claude aliases. A run must resolve to a provider, model and effort
that are valid together: a type that says `sonnet` must not leak that into a Codex run.

- Keep the "latest stays latest" principle: no exact model IDs are required. It must be
  possible to say "Codex, with its default model".
- `effort: default` means: don't pass an effort.
- Planning must decide the exact fields and precedence rules, and keep existing
  `config.md`, `project.md`, type and task files valid.

### R4. Reviews by the other provider by default

By default, code reviews **and plan reviews** run on the provider that did not do the work
being reviewed.

- Can be overridden or turned off per config, project, task (so per job, through its plan)
  or reviewer.
- The plan reviewer on `000-plan` is currently fixed by the orchestrator; it must follow
  the same default and be configurable.
- "The provider that did the work" is whatever actually ran the work run, so it stays
  correct when a work run is switched to the other provider.
- Reviewers also remain usable as native subagents.

### R5. A launcher script

CLI runs are started by one script in this repo, used by both orchestrators, so flags are
built in one place and not composed by a model.

- Locates the CLIs from `config.md`, falling back to `PATH`.
- Applies permissions by run kind (R6).
- Keeps the exact command and the CLI's log next to the run's files.
- Reports success only if the process succeeded **and** a valid output file exists.
  A missing or failed report is never a pass.
- Has automated tests that use stand-in CLIs, so testing costs no model usage.
- Prefer no dependencies beyond what ships with macOS.

### R6. Permissions

- **Review and decide runs** must not be able to change workspaces. If that means they
  can't write their output file, the launcher captures their final response into it. The
  spec's "chat reply is never used" rule, `docs/runs.md` and the launch prompt need to
  state this variant.
- **Review runs need to see the diff** (`git diff`, `log`, `show`) on both providers.
- **Work runs** can write the job's files and the workspaces their task names, including
  committing to git. For Codex this needs the repo's git directory as a writable root.
  Document that this also exposes git hooks and config.
- Never use `--dangerously-skip-permissions`,
  `--dangerously-bypass-approvals-and-sandbox` or `danger-full-access`.
- CLI runs should not inherit the user's hooks, plugins or MCP servers.

### R7. Failure and out of usage

If a CLI run fails (usage limit, not logged in, missing binary, crash, invalid output), the
job **halts** and tells the person which provider failed, why, and where the log is. No
automatic switch to the other provider. The person can change the setting and resume.

### R8. Concurrency and long runs

- A round's reviewers, native and CLI mixed, run in parallel; the orchestrator waits for
  all of them.
- CLI runs can outlast a foreground shell timeout (10 minutes in Claude Code), so they
  must be run in a way that survives it.
- Resume and crash recovery work for CLI runs.

### R9. Records

Briefs and records show which provider, model, effort and launch method each run used.

### R10. Reference docs

`docs/cli/claude-cli-reference.md` and `docs/cli/codex-cli-reference.md` are part of the
repo (already copied in). Correct them where testing shows they're wrong or incomplete.
Note that `-p` means "print" in Claude and "profile" in Codex.

## Observed on this machine (November 27, 2026)

Claude Code 2.1.332; Codex CLI 0.171.0-alpha.13.2 at
`/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex` (not on `PATH`, logged
in).

- `claude -p --output-format json` launches from inside a Claude Code session and returns
  `result`, `is_error`, `permission_denials`.
- `codex -a never exec -s read-only --skip-git-repo-check --ephemeral -C DIR -o FILE -`
  works from a Claude Code session; `FILE` held exactly the requested text. `-a` is a
  top-level flag and goes before `exec`.
- `codex exec` accepts `--add-dir`, `-C`, `--ignore-user-config`, `-m`, `-c`.
- Codex `workspace-write`: `git commit` fails on `.git/index.lock`; it succeeds with
  `-c 'sandbox_workspace_write.writable_roots=["<repo>/.git"]'` (tested with
  `codex sandbox`). Linked worktrees may also need the common git directory (untested).
- Inside a Codex sandbox, `claude` is logged out with network off and logged in with it
  on.
- A Codex sandbox can't start inside another (`sandbox_apply: Operation not permitted`).
  So a Codex orchestrator has to run the launcher outside its sandbox, through an approval
  or rule. Planning should find the narrowest way.
- A Claude run with `--tools "Read,Grep,Glob,Bash" --permission-mode dontAsk` and
  `--allowedTools` limited to Read, Grep, Glob and `Bash(git -C * log|diff|show *)` ran
  `git log` and was denied `touch`. It exited 0 with the denial listed in
  `permission_denials`, so a denial alone shouldn't fail a review. Such Bash rules are not
  a security boundary (`git diff --output=` writes files).
- Codex docs (learn.chatgpt.com, agent-configuration/subagents): native subagents exist,
  but model and effort are requested in prose or set in `.codex/agents/*.toml` files, with
  no documented per-spawn parameter. Subagents inherit the parent's sandbox.
- The local Codex config enables several plugins and MCP servers that runs shouldn't
  inherit.

## Out of scope

- Automatic fallback between providers
- Concurrent tasks or jobs, a code orchestrator, other providers

## Constraints on building this

- Work on branch `cli-runners` in the worktree `/Users/shane/air/harness-cli-runners`.
  Don't touch the main checkout (the running harness reads it), and don't merge to main.
- Codex may be used only for short smoke tests with trivial prompts. Building and
  reviewing use Claude.
- Don't edit `~/.codex` or `~/.claude`. If setup there is needed, document it for the user.

## Decisions after plan review round 1 (from the user, November 27, 2026)

These add to the requirements above and win where they differ. The user considered the
size of the round 1 draft plan (nine tasks) and chose to keep its structure: the CLI
probe, three launcher tasks, and separate spec, orchestrator, entry-point, smoke and
end-to-end tasks.

- **D-A. No sandbox escape (required).** A sandboxed Codex orchestrator must not be able
  to edit the launcher, its libraries or `config.md`. Verify by testing which paths are
  writable, including the session's working directory.
- **D-B. Codex work runs.** A Codex work run whose task names a workspace is launched
  through the CLI by default, with write access limited to that run's job files and
  workspaces. Native is opt-in, with the sandbox setup documented. If Codex writing proves
  too hard, the acceptable fallback is Claude doing the work and Codex reviewing through
  the CLI with its output captured to a file; report that clearly rather than hiding it.
- **D-C. Progress.** Keep the background supervisor (start, wait, status). The user also
  wants live progress from CLI runs: stream each CLI's events to the run's log, and have
  `status` and `wait` show each run's latest activity, which the orchestrator relays. Typing
  into a running CLI run is out of scope; a run that needs the user halts with its
  questions and the job is resumed.
- **D-D. Folder protections are optional.** The allow-list of workspace roots
  (`allowed_workspace_roots`) and any further protective layers beyond D-A and R6 are a
  separate task, last in the plan, with nothing depending on it. Its first action is to
  halt with `needs-human` and ask the user whether to do it. The user either records
  approval in the task file and resumes, or removes the task. Earlier tasks and the
  end-to-end report must not rely on it.
- **D-E. Claude reviewer sandbox.** Keep the OS-level Bash sandbox for Claude CLI review
  and decide runs, with a test showing that it actually blocks workspace writes.
