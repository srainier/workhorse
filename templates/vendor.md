# Workhorse in this repository

Vendored from https://github.com/srainier/workhorse at `<revision>`.
Keep `workhorse/` read-only. The upstream root AGENTS.md and CLAUDE.md are deliberately
omitted. See [the setup and upgrade guide](workhorse/docs/vendoring.md).

## Starting a job

Open Claude Code at the repository root. Replace REPO below with the output of `pwd -P`
and the example request with your own.

> Read HARNESS.md and workhorse/orchestrator.md. Use data root REPO/harness.
> Start a job in project <project> to document how to run the tests.

For later sessions, name the same data root and project and ask to resume or check the
job by ID. Without a project name the orchestrator uses `_default`, which has no workspace.

## Session rules

Only orchestrate on explicit request. A run given a brief follows that brief instead.
Use this setup only in a trusted checkout. Native runs share the session's permissions,
including write access for reviewers. The limits in workhorse/docs/runs.md rely on cooperation.

- Use runtime `claude`. Check that `harness/config.md` points at this checkout's
  `workhorse/` and the selected project's workspace points at this repository root.
  Stop on a mismatch and ask the owner to update paths.
- Record `workhorse@<short>` as the job's harness version. Append `-modified` if
  `git status --porcelain -- workhorse/` at the root shows changes.
- Follow workhorse/orchestrator.md. Use `harness-run resolve` before each brief.
  Only native Claude subagents are allowed. Halt with `error` on any other result.
  Never launch CLI runs or orchestrate from Codex here. The generated
  `harness/projects/AGENTS.md` is for standalone Codex setup only.
- Each named project has its own context, types and jobs under `harness/projects/`.
  All use the same Git checkout. Run one job at a time.
- Workers commit only their own code paths on this branch. Never stage `harness/`
  or `workhorse/` as worker changes. Write only the harness outputs the brief allows.
- The owner saves job state. After a task, halt or completion, review the changes in
  `harness/` for secrets and unrelated files, commit the intended state and push the
  branch if needed before discarding an ephemeral checkout. No automatic pushes.
