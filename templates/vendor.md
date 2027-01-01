# Workhorse in this repository

Use Claude Code with the Agent tool in a trusted checkout. Native reviewers share
the session's write permissions. Keep workhorse/ read-only. Its VERSION file pins
the upstream commit. See [the guide](workhorse/docs/vendoring.md).

## Start a job

> Read HARNESS.md and workhorse/orchestrator.md. Use this checkout's harness/
> as the data root. Start a job in project <project> to document how to run the tests.

For later sessions, give the same project and the job ID to resume or check.
Only orchestrate on explicit request. Runs follow their brief. Resolve the data
root from the physical repository root, ignoring HARNESS_HOME. Use one job at a time.

## Checkpoints

Checkpoint policy: push

Use the vendored checkpoint procedure in workhorse/orchestrator.md. Before the
first job, verify the current branch and its upstream are approved for job data
and worker commits. Use a dedicated branch. Change the policy above to `local`
to commit without pushing, or `manual` for owner-managed persistence. Local or
manual state may disappear with an ephemeral checkout.
