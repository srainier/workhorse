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
preserving the existing content. AGENTS.md stays untouched. If CLAUDE.md is
a symlink to a regular file within the checkout, the installer prints the block.
Review it, prepend it to that file manually, commit the target and retry.
Links outside the repository are refused.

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
Ordinary failures, Ctrl-C and SIGTERM trigger rollback. A crash or SIGKILL
can leave partial files, including a temporary 20000101-0000-check-* job, with
the CLAUDE.md block still missing. On retry inspect the listed staging and
destination paths against `git status --untracked-files=all`. Move only confirmed
partial outputs and the stale staging directory aside, check CLAUDE.md for a
partial or duplicate block, then reinstall. For --add-project keep the existing
runtime and all previous projects.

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
   dedicated branch and an approved origin remote. Authorize pushing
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

Check that the launcher is staged with mode 100755. In push mode check
`git remote get-url --push origin` and `git branch --show-current` before
authorizing the first checkpoint. A new branch needs no existing upstream.
Run `git ls-remote --symref origin HEAD` to identify the default branch. Push
mode refuses that branch or a remote without an advertised default. Start from
an initialized origin and use a dedicated branch, e.g. `git switch -c job-billing`.
If it accidentally tracks main, check the destination and use
`git branch --unset-upstream` on the job branch before retrying. After verification,
the command records the same-name origin branch in Git config. It leaves narrow
fetch rules unchanged, so `@{u}` may still be unavailable in single-branch clones.

### Python applications

The snapshot contains its own ruff.toml exclusion. For tools that override nested
configuration, explicitly exclude both directories in the app. For a flat-layout
setuptools app, merge these exclusions into the existing discovery configuration.
Preserve existing settings and verify a wheel build. For setup.py use the same
patterns as the exclude argument of find_packages or find_namespace_packages.

```toml
[tool.setuptools.packages.find]
exclude = ["workhorse", "workhorse.*", "harness", "harness.*"]

[tool.ruff]
extend-exclude = ["workhorse", "harness"]
```

## Run a job

Paste the installer's start prompt in a fresh Claude Code session at the app
root. Substitute your request for the example. The session creates
`harness/projects/billing-api/jobs/<job-id>/` with the request, job state and first
planning task. Always name the project. The reserved `_default` has no workspace.

### Persistence and recovery

Use the printed push authorization only for an approved dedicated branch. Remove
it for local and manual policies. Checkpoint policy is the single line in
HARNESS.md. The orchestrator invokes the following after job creation, after each
step including each round and task, after halt renames and on completion.

```sh
workhorse/bin/harness-run checkpoint --job "$job_dir" --branch "$job_branch" --push
```

Use the absolute job directory and the branch recorded in job.md. Omit --push
for local mode. Manual mode refuses the command. The command saves job files,
project context/, decisions.md, obligations.md and handoff.md. It refuses embedded repositories. Workers commit their own code.
Ignored application files outside these paths are never backed up. Push sends
**all outgoing commits** to origin, then checks the remote branch against the
saved commit. Review the destination, outgoing commits and sensitive contents.
Git cannot tell whether a commit belongs to the job or whether it contains secrets.

**Read the exit status.** Zero means a complete checkpoint in the selected
mode. Exit 4 means a partial checkpoint. The listed dirty, staged and untracked
files outside its scope and ignored files within it remain local. Check the
reported commit before leaving the checkout. Preserve unfinished worker changes
for the recovery run and save owner edits separately. Disposable caches may stay
ignored. Fix exclusions for required outputs before relying on a new clone.

Other errors require intervention. If a commit hook added an unexpected path,
the launcher blocks pushes and records the commit in a local Git marker.
Inspect `git show <commit>`, fix the hook, and have the owner correct or approve
the local history before removing the reported marker. Never blindly retry a push.

Save the first verified resume prompt outside the checkout. During long runs the
orchestrator aims for a quiet checkpoint every 30 minutes when the runtime allows.
There is no independent timer. Blocking sessions and busy workers can leave a
longer gap. Only the last verified push survives loss of the checkout.

On push rejection, keep the original checkout. Worker and checkpoint commits
may be local only. Stop, inspect divergence and permissions, resolve with the
owner and retry the same command without forcing. In a new session after the
old one stops, use the saved prompt, for example

> In a fresh clean clone run `git fetch origin refs/heads/job-billing:refs/heads/job-billing`
> then `git switch job-billing`.
> Read HARNESS.md and workhorse/orchestrator.md. Resume job 20260101-0000-docs in
> project billing-api using this checkout's harness/. I authorize checkpoint pushes
> to origin/job-billing only.

Do not switch away from unsaved work. Check the recorded branch and job ID.
Re-evaluate old absolute paths in requests, notes and briefs before using them.
Keep new references portable with ws:repo/ and the harness path prefixes.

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

On upgrade, replace model-only type copies with `role_models`. Check any remaining
specialist or override against §14 and set `review_rules_version: 4` in its
frontmatter. Resolve refuses types without the current declaration.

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


### Migrate a hand-vendored installation

Finish or explicitly abandon every open job using the old runtime first. Archive
the old checkout or tag a recoverable commit. Frozen tasks and plans may use old
workspace names and cannot be resumed under the new layout. Keep their history
intact and start new jobs for remaining work.

1. Generate a reference install with the same project names in a fresh repository.
   Replace the old workhorse/ with the complete snapshot including VENDORED and VERSION.
2. Merge the new config (`vendored: true`, `harness_path: ../workhorse`, native
   Claude settings) and update each named project to one Git workspace named
   `repo` with quoted path `".."`. Keep _default empty. Update live guidance and
   custom types to use ws:repo/. Remove obsolete standalone Codex entry instructions.
3. Move project decision ledgers and project tools that should travel with job
   state under the project's context/ and update references. Commit other project
   files separately. Checkpoints include context/, handoff.md, decisions.md, obligations.md and the active job.
4. Merge the checkpoint policy, environment notes and CLAUDE.md block. Replace old
   absolute paths and manual Git procedures. Commit and test a new small job on
   a dedicated branch, then verify its first checkpoint from a fresh clone.

### Planning and timing on upgrade

Recheck version 4 overrides against the current §14 planning and limit rules,
including independent contract review. Prefer role_models for model selection.
The orchestrator records native observations inside each job in timing.json.
The normal job checkpoint includes this file. Treat ignored timing evidence as
an incomplete save. Never pause for routine checkpoints, even mid-run.
On clone or rollback use the restored journal and record recover
before dispatch. A different boot can preserve sequence without preserving
elapsed time. Leave old records alone and never backfill from provider times.

### Stage 2

Pin the full runtime and upgrade overrides to role version 4, or keep
built-in roles and use role_models alone. Configure verification in project.md
as in spec §19. Keep sanitized native import files outside Git and copy into
the data root only while importing. Remove the staging copy before checkpoint.
After book or import-usage use the same authorized checkpoint and completion
check, including retry of a failed push. Brief identities, verification.json
and usage.json travel with the job. No synthetic timing pause on save.

Runner-installed suites live outside the snapshot. Provision them separately
on each trusted runner. Missing or denied suites remain blocked. Do not
change sandbox permissions to run a job-provided script. Use the ordinary
checkpoint after each recovery, verification or usage transition.

### Project evidence upgrade

Follow [the migration guide](project.md) and upgrade the whole snapshot.
Use role version 4 or model-only role_models. The owner separately commits
reviewed rules and pins. Remove temporary approval before checkpoint.
The two project registers, project-history.md and referenced decision
archive pages travel with each checkpoint. When two cited jobs have
unsaved work on the same project branch, select both explicitly.

```sh
workhorse/bin/harness-run checkpoint --job "$job_dir" --include-job "$other_job_dir" --branch "$job_branch" --push
```

Repeat --include-job for additional matching job directories. Omit --push
for local policy. Requests and withdrawals alone do not require saving
the other job. Keep the owner approval history in config.md and commit
that configuration separately before moving to another clone. After restoration compare ledger heads, run audit on each
referenced job and project --show before resuming. Restore missing source
history before using any gate. Git divergence requires owner reconciliation.

Checkpoint refuses ignored files anywhere in a cited job, including an
otherwise clean job outside --include-job. In other selected jobs it
refuses ignored task files and Markdown, JSON and JSONL evidence, including
numbered handoff pages. Move disposable caches out of the evidence tree
or have the owner correct exclusions. Never force-add private data. Outside
changes and unrelated ignored caches in uncited jobs still produce exit 4.
