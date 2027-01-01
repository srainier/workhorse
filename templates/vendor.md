# Workhorse in this repository

Use Claude Code with the Agent tool in a trusted checkout. Native reviewers share
the session's write permissions. Keep workhorse/ read-only. Its VERSION file pins
the upstream commit. See [the guide](workhorse/docs/vendoring.md).

## Start a job

> Read HARNESS.md and workhorse/orchestrator.md. Use this checkout's harness/
> as the data root. First verify the current branch is a dedicated job branch
> distinct from origin's default. Only then do I authorize creating and pushing
> its same-name branch on origin, including job state and worker commits.
> Start a job in project <project> to document how to run the tests.

Exit 4 means the listed files remain local even after a verified push. Preserve
the checkout for recovery. Keep the resume prompt from the first checkpoint. In a new session fetch and
check out that branch on a clean checkout before resuming. Remove the push
authorization from the example for local and manual mode.
Only orchestrate on explicit request. Runs follow their brief. Resolve the data
root from the physical repository root, ignoring HARNESS_HOME. Use one job at a time.

## Checkpoints

Checkpoint policy: push

Use the vendored checkpoint procedure in workhorse/orchestrator.md. Before the
first job, verify the current branch and origin are approved for job data
and worker commits. Use a dedicated branch. Change the policy above to `local`
to commit without pushing, or `manual` for owner-managed persistence. Local or
manual state may disappear with an ephemeral checkout.
