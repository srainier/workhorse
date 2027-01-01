# Run Workhorse inside a repository

Use this layout when a Claude Code session has just one checkout and you want the
job history to travel with the code.
One snapshot serves every project. Each project can have its own scope, run types,
context and jobs.

**Use a trusted repository and native Claude Code subagents only.** Reviewers share
the session's write permissions. There is no per-run sandbox or cross-provider review.
The orchestrator checks each resolution and halts on CLI or another provider. The
launcher itself doesn't enforce this policy. Even a CLI review can start Git outside
its sandbox when the data root is in a work tree ([spec §9.9](spec.md#99-limits)).
For CLI runs or Codex orchestration use the [standalone setup](../README.md#setup-once-in-an-ordinary-terminal).

## Install from a separate Workhorse checkout

You need Git, tar, Python 3.9+ at `/usr/bin/python3` and a Claude Code session with
the Agent tool for running jobs. Use the application checkout where jobs will run.
Like `harness-run init`, setup refuses temporary directories and paths under a
directory named `projects`. Choose a stable path shared by future sessions.

From the root of your application repository, set `wh` to a trusted Workhorse checkout.

```sh
wh="$HOME/src/workhorse"
git -C "$wh" log -1 --oneline
"$wh/bin/vendor-workhorse" "$(pwd -P)" billing-api
git status --short --untracked-files=all
```

For multiple projects, pass all names on the first invocation, for example
`"$wh/bin/vendor-workhorse" "$(pwd -P)" billing-api simulator devx`.
Use lowercase letters, digits and single hyphens between words. Setup refuses an
existing destination at any of the three top-level paths below. It never stages,
commits or pushes changes and leaves your root AGENTS.md and CLAUDE.md alone.

| Path | What to do with it |
|---|---|
| `workhorse/` | Keep read-only. This is a Git archive of Workhorse HEAD, excluding its root AGENTS.md and CLAUDE.md. Those address people and agents developing Workhorse. Local uncommitted changes are excluded. |
| `HARNESS.md` | Keep the source revision, session rules and a sample prompt here. |
| `harness/` | Commit this data root with the application. Setup uses the same initializer as `harness-run init`. Its local .gitignore excludes runtime/. |

## Configure the projects

Open `harness/projects/billing-api/project.md`. Replace the description and add
build commands, quick checks and the tests required before handoff. The workspace
name matches the project slug. Its absolute path is the Git root, so
`ws:billing-api/src/` means the checkout's `src/`. Workers commit only their own
paths on the current branch. Keep job files out of worker commits.

- Put shared environment notes in `harness/context/` and common custom types in
  `harness/types/`. Put project decisions and conventions in each project's
  `context/`. Empty folders have a .gitkeep so they survive a clone.
- To add a project later, create `harness/projects/simulator/{context,types,jobs}`
  and copy just the first project's `project.md`. Change both names, the description
  and the body. Keep the workspace at the Git root. For a scoped project, add
  “Change only files under simulator/” to its workspace notes and list its tests.
  Its paths start with `ws:simulator/simulator/`. For work spanning components,
  list the allowed directories instead. Projects share a branch, so run one job at a time.
- Leave `_default` without workspaces. Always name a project when asking for code changes.
  The initializer's `projects/AGENTS.md` is for standalone Codex sessions and is unused here.

### Optional model choices

The installer keeps the built-in Sonnet types. To customize the models,
copy the following files from the repository root, then edit only their frontmatter
`model` lines. Check alias availability in your Claude session first.

```sh
for role in planner decider worker; do
  cp "workhorse/types/$role.md" "harness/projects/billing-api/types/$role.md"
done
```

Set planner and decider to `fable` and worker to `opus`. Both reviewers inherit
`sonnet`. A task can override its type, and type settings beat project and global
defaults. For a specialist reviewer, copy `reviewer.md` under a new filename, change
its `name` to match, describe its focus and ask the planner to use that type.

## Start and resume

Optionally add this paragraph to the application's CLAUDE.md, keeping existing rules.

> When explicitly asked to start, resume or check a Workhorse job, read HARNESS.md
> and follow workhorse/orchestrator.md using this checkout's harness/ as the data
> root. If given a brief, follow the brief instead. Keep workhorse/ read-only.

Review the generated files, including any paths excluded by application ignore rules.
Check that the launcher works and runtime files are ignored before committing.

```sh
workhorse/bin/harness-run resolve --help
git check-ignore harness/runtime/example
git add -- workhorse harness HARNESS.md
git diff --cached --stat
git commit -m "Vendor Workhorse and initialize billing-api" -- workhorse harness HARNESS.md
```

Include any CLAUDE.md edits separately. Open Claude Code at the root and use the
prompt in HARNESS.md with your absolute path. For example,

> Read HARNESS.md and workhorse/orchestrator.md. Use data root /home/user/app/harness.
> Start a job in project billing-api to document how to run the tests.

The orchestrator creates `harness/projects/billing-api/jobs/<job-id>/` with the
request, job state and first planning task. To resume, use the same introduction
and ask “Resume job <job-id> in project billing-api.” Ensure the old session has stopped.

Requests, briefs, logs and outputs can contain private information. Review them
before committing. In an ephemeral checkout, save state after each completed task
and on halt or completion. Push the branch before the checkout disappears.
The owner handles this checkpoint unless the repository explicitly authorizes
the orchestrator to do so.

## Move or upgrade

**Moved checkout.** Before starting a session, update `harness_path` in
`harness/config.md`, every workspace `path` in named projects, and the launcher
reference in `harness/projects/AGENTS.md`. Check local instructions for old paths too.
Re-running init preserves existing files.

**Upgrade.** Between jobs, start from a clean branch. Install the desired Workhorse
commit into a fresh disposable Git checkout outside temporary directories. Replace
the application's entire `workhorse/` with that snapshot so removed files disappear.
Merge the new HARNESS.md revision and version string into your local instructions.
Keep your existing `harness/`. Compare its config and copied types against the new
templates and built-ins, reconcile changes, review the Git diff and commit before
starting a new job.
