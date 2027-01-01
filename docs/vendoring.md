# Run Workhorse inside an application repository

Use this layout for a trusted Claude Code session with the Agent tool. One pinned
snapshot serves several projects. Each project has its own scope, types, context
and jobs on the same branch. Run one job at a time.

**Native Claude only.** Reviewers share the session's write permissions. There is
no per-run sandbox or cross-provider review. CLI runs can start Git outside their
sandbox when the data root is in a work tree (spec §9.9). Use a separate standalone
installation outside the app for CLI runs or Codex orchestration.

## Install

Use Git, tar and Python 3.9+ at /usr/bin/python3. Start at the physical root of the
application checkout, on a dedicated branch. Use a trusted, separate Workhorse
checkout. A parent directory named projects is fine. Temporary locations such as
/tmp are refused for the application data root.

```sh
wh="$HOME/src/workhorse"
git -C "$wh" log -1 --oneline
"$wh/bin/vendor-workhorse" "$(pwd -P)" billing-api
git status --short --untracked-files=all
```

Pass more names in that command to create several projects at once, for example
`billing-api simulator devx`. Names follow spec §4 (lowercase letters, digits and
single hyphens between words, up to 100 characters).

**Cloud session with only the app checkout.** If GitHub access is available, ask
Claude Code to do the following, supplying the trusted tag or commit you want.

> Clone https://github.com/srainier/workhorse.git into a separate writable directory
> outside this repository. Check out the requested revision. From the app root run
> the checkout's bin/vendor-workhorse with this app's absolute root and project
> billing-api. Show me the generated files and start prompt. Do not start a job.

Otherwise supply a trusted Workhorse Git checkout via the session's file transfer.
The installer archives committed HEAD, so include Git history. It never commits
or pushes. It creates the following files and prepends a marked block to CLAUDE.md,
preserving the existing content. AGENTS.md stays untouched.

| Path | Purpose |
|---|---|
| `workhorse/` | Read-only launcher, libraries, types, templates and runtime docs. VERSION pins the upstream commit. Tests and installer are omitted. |
| `harness/` | Tracked data root. Only runtime/ is ignored by its own .gitignore. |
| `HARNESS.md` | Session entry point and owner-controlled checkpoint policy. |
| `CLAUDE.md` | Brief precedence and orchestration entry point. Reload the session after installation. |

The installer checks Git ignore rules for generated files and sample job outputs,
then runs a real worker resolution for each project without calling a model.
If Git ignores required files, narrow patterns like `lib/` to `/lib/` or add
targeted exceptions for Workhorse. Check with `git check-ignore -v <path>`.
Keep secret exclusions. Sample paths cannot anticipate every future artifact.
The installer rolls back on ordinary failures. After a forced interruption inspect
`git status` and any `.vendor-*` staging directory before retrying. Preserve user
files and move incomplete generated paths aside. Setup refuses existing destinations.

## Configure and commit

1. Edit `harness/projects/billing-api/project.md` with scope, build commands, test
   tiers, timings and concurrency rules. Record durable decisions in its context/
   and shared network or environment limits in `harness/context/environment.md`.
   Keep application tests and linters scoped to application files. For example,
   set pytest's `testpaths` to your test directories and add `workhorse` and
   `harness` to Ruff's `extend-exclude`. Exclude both from package discovery.
2. Review the generated CLAUDE.md block and any conflicting AGENTS.md rules.
   Briefed runs follow their assignment. Workers commit only their own code paths.
3. Choose a checkpoint policy in HARNESS.md. **Push is the default.** Use a
   dedicated branch with an approved same-name upstream, and authorize pushing
   job data and worker commits before orchestration. Requests, briefs and outputs
   are recorded in Git. Keep credentials and private inputs out of jobs. Use
   `local` for local commits or `manual` to manage persistence yourself.
4. Review and commit the install. Include tool configuration edits separately.

```sh
git add -- workhorse harness HARNESS.md CLAUDE.md
git diff --cached --stat
git ls-files --stage workhorse/bin/harness-run
git commit -m "Vendor Workhorse and initialize billing-api" -- workhorse harness HARNESS.md CLAUDE.md
```

Check that the launcher is staged with mode 100755. For push mode, publish the
branch to the intended remote and set its upstream before starting a job.

## Run a job

Paste the installer's start prompt in a fresh Claude Code session at the app
root. Substitute your request for the example. The session creates
`harness/projects/billing-api/jobs/<job-id>/` with the request, job state and first
planning task. Always name the project. The reserved `_default` has no workspace.

The orchestrator checkpoints after each task and on halt or completion. A push
also carries worker commits. These are instructions for the session, so verify
the first checkpoint on the remote. Mid-task work can disappear with the checkout.
After the old session stops, ask a new session to read HARNESS.md and
workhorse/orchestrator.md and resume the project and job by ID.

## Add projects and choose models

Use the separate source checkout matching workhorse/VERSION. For example,

```sh
"$wh/bin/vendor-workhorse" --add-project --scope simulator/ "$(pwd -P)" simulator
```

This adds only the new project. Review and commit it. Every project's Git workspace
is `repo`, so simulator files use `ws:repo/simulator/`. Scope is a worker instruction,
not a filesystem boundary. Use `harness/types/` for shared custom types or
`harness/projects/simulator/types/` for specialists. Give a specialist its own
filename and matching name and ask the planner to use it.

The five built-in roles use Sonnet. To change three models without copying their
instructions, replace `role_models: {}` in that project's frontmatter with

```yaml
role_models:
  planner: fable
  decider: fable
  worker: opus
```

Check alias availability in your session first. The two reviewers keep their
built-in settings. Explicit task and reviewer choices still win. A setting that
would require CLI causes resolution to fail before launching.

## Move or upgrade

A clone needs no path edits. Both `../workhorse` and workspace `..` are relative
to the data root. Use the new checkout's absolute data root in prompts.
Check any custom notes and outstanding job inputs for machine-specific paths.

Upgrade between jobs on a clean branch. Install the desired commit into a separate
disposable Git checkout outside temporary directories. Replace the application's
entire workhorse/ with that snapshot, including VERSION. Keep the existing harness/
and compare its config, projects and custom types with the new templates. Reconcile
the marked CLAUDE.md block and HARNESS.md policy. Review ignored paths and the
Git diff and commit the upgrade before starting another job.
