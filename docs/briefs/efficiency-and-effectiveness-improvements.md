# Workhorse improvement requirements

**Scope** — Improve accuracy, recovery and execution efficiency in `srainier/workhorse`. The baseline is version `d359444` vendored in `srainier/not-canoe`. Implement upstream and adopt through a vendor upgrade. Preserve existing job histories and keep project-specific policies configurable.

Requirements are ranked by expected impact. The **Requires** column lists direct prerequisites. Independent items may proceed in parallel.

## P0 — Prevent lost findings and inconsistent job state

| ID | Requirement | Requires | Acceptance check |
|---|---|---|---|
| R01 | Give each finding a stable ID across rounds, tasks and jobs. Retain source citations, severity history, owner, disposition and closure evidence. | None | Two reports of the same defect can share one ID while preserving both reports. |
| R02 | Track task completion, review approval and risk resolution independently. Require an explicit disposition for every critical, high or acceptance-blocking finding. | R01 | Approving a corrected report leaves the underlying defect open and its release restriction in force. |
| R03 | Provide a read-only audit of job state, task records, run history and finding references. | None | Detect a missing record, inconsistent status and a citation that appears only in prose. Identify each affected file. |
| R04 | Generate briefs, record outcomes and advance job state through validated, repeatable operations. | R03 | Repeating a partially completed operation produces one record and one valid transition. |
| R05 | Carry unresolved obligations into relevant plans, briefs and handoffs. Record the receiving task or owner and any condition that blocks progress. | R02, R04 | A deferred high appears in the receiving job and blocks the specified milestone until its condition is met. |

## P1 — Improve recovery and reduce repeated work

| ID | Requirement | Requires | Acceptance check |
|---|---|---|---|
| R06 | Record authorized plan changes and instruction overrides with their source, scope, effective time and required rechecks. Preserve the original plan. | R04 | Affected active workers acknowledge the change. Later briefs apply it only to the intended tasks. |
| R07 | Checkpoint active runs, partial work, pending approvals and the next action. Generate a current handoff on resume. | R04, R06 | Two resume attempts preserve partial work, respect pending approvals and launch no duplicate worker. |
| R08 | Require planner checks for current assumptions, dependencies, conflicting requirements, scope boundaries and testable exit criteria. Retain independent plan review. | None | A plan with incompatible task contracts identifies the conflict before publication. |
| R09 | Assign independent specialists by risk and retain them through relevant fixes. Scope repeat reviews to changes, prior findings and affected controls. | R01 | A specialist-only finding returns to the relevant specialist. A changed boundary triggers broader review. |
| R10 | Detect recurring defect families across rounds and escalate them for a rule-level fix and regression cases. | R01 | A second variant of the same failure prompts a test covering both variants before closure. |
| R11 | Capture each verification claim’s revision, command, result and evidence location. Distinguish passed, failed, blocked and unrun checks. | None | A blocked check or missing evidence cannot support a passing claim. |
| R12 | Record launch and completion times from a common clock. Separate execution, waiting and pauses. Capture token usage and cost when available. | None | A paused run reports separate durations. Unavailable usage or cost is marked unknown. |

## P2 — Optimize decisions and measure outcomes

| ID | Requirement | Requires | Acceptance check |
|---|---|---|---|
| R13 | Allow automatic revision for uncontested, reproducible, in-scope findings with an explicit remedy. Retain the decider for recurrence, disputes, sensitive controls and exceptions. | R09, R10 | Before enabling automation, compare proposed actions and remedies with actual decisions in a trial that leaves routing unchanged. |
| R14 | Generate job retrospectives and cross-job comparisons covering rework, recurring findings, unresolved risks, verification outcomes, elapsed time and available cost. | R05, R10, R11, R12 | Totals reconcile to source records. Repeated reports of one defect remain distinguishable from unique defects. |

## Implementation sequence

Each row is the earliest stage at which the listed work can start. Prioritize P0 within each stage. Advance individual items as soon as their direct prerequisites are complete.

| Stage | Eligible requirements |
|---|---|
| 1 | R01, R03, R08, R11, R12 |
| 2 | R02, R04, R09, R10 |
| 3 | R05, R06, R13 |
| 4 | R07, R14 |
