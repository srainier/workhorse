# Harness

A file-based harness for agent work. A large effort is broken into many small,
independent runs that can be paused, resumed and inspected, so no session grows a huge
context.

- An **orchestrator** only delegates. It never plans, reviews or does work.
- All work happens in **runs**, one subagent each, with a configurable model and effort.
- Runs communicate **only through files**. Everything is recorded.
- A job's **plan** is a DAG of **tasks**, written by a planner run and frozen once the job
  is running.
- Each task has a work run and optional **review** runs, which cycle for at most 3
  rounds, with a **decider** run for judgment calls and one retry after a rejection.

## Files

| Path | What it is |
|---|---|
| `docs/spec.md` | The specification. Authoritative. |
| `orchestrator.md` | Instructions for the orchestrating session. |
| `docs/runs.md` | What every run must know. |
| `docs/severity.md` | Review severities: critical, high, medium, low. |
| `types/` | Built-in subagent types: `planner`, `plan-reviewer`, `worker`, `reviewer`, `decider`. |
| `templates/` | The format of every harness file. |

Your own data (global context, your subagent types, projects and jobs) lives in the
**data root**, `~/.harness` by default (`$HARNESS_HOME` to change it), not in this repo.

## Using it

In a Claude Code session (Sonnet, default effort, is enough for orchestrating):

> Read `/Users/shane/air/harness/orchestrator.md` and act as the orchestrator. Start a new
> job in project `_default`: <your request>

To resume:

> Read `/Users/shane/air/harness/orchestrator.md` and act as the orchestrator. Resume job
> `<job-id>` in project `<project>`.

The first run creates the data root if it doesn't exist.

## Versioning

Each job records the harness commit it was created under (`harness_version` in `job.md`),
so commit changes to the harness before starting jobs that should use them.
