# Workhorse efficiency and effectiveness improvements

Reduce avoidable work while preserving independent review, recoverable job state and accountability for open findings. Tasks remain sequential. Stages are in priority order. **Requires** lists direct dependencies. A dash means no prior requirement is needed.

## Implementation prerequisites

- Update [the specification](../spec.md) before changing behavior. Start with review decisions. For R04 authorize mechanical state changes only. For R06 define amendments to frozen plans. The orchestrator applies rules and leaves judgment to runs.
- Before any code change, establish a passing baseline on a supported non-root runner. Resolve environment failures or document narrow skips for demonstrably unsupported probes.
- On upgrade, verify that resolved planner, worker, reviewer and decider instructions reflect the new rules, including project overrides. In vendored projects, replace type overrides that differ only by model with `role_models`. Preserve historical records.

## 1. Audit jobs and simplify review decisions

### R13 + R10 — Revision and recurrence

Handle failed, halted or interrupted reviews and explicit rejection first. Route malformed or ambiguous reviews to a decider. For open critical or high findings, apply the first matching rule below.

| Condition | Required action |
|---|---|
| Round limit reached, including a one-round task | Apply R02a. From round two, include the recurrence assessment in the same ruling. |
| Round two or later | Send every open critical and high to one decider. Identify recurring causes across rounds or tasks. For criticals, revision is mandatory and the decider prescribes the general fix and regression cases. For highs on ordinary tasks, prescribe a fix or justify deferral. |
| Round one with a critical or high flagged as non-repairable | Send the round to a decider. Criticals still require revision while rounds remain. |
| Other first rounds | Revise automatically. The worker answers every critical and high. |

For plans, the decider cannot defer high findings. While rounds remain, the planner must revise the plan to address each one.

Reviewers may list non-repairable IDs in the optional frontmatter field `non_repairable` (e.g. `[H1]`). Explain each in the review body. Omission means all findings are repairable. The decider brief lists all earlier reviews of this task and findings carried by completed tasks in the job, using existing record citations.

**Acceptance check** — An unflagged first-round high triggers revision directly. Flagging it invokes the decider. A repeated second-round critical with a round left gets a general remedy and cannot be deferred.

| ID | Requirement | Acceptance check | Requires |
|---|---|---|---|
| R03 | Audit job state, records, run history and citations to finding headings without modifying files. A missing plan record is unexplained unless the job explicitly marks the plan as imported. | For a done job with a running task, a missing record and a broken citation, name all three affected paths and change nothing. | — |
| R02a | At the limit, record a decider ruling for every open critical or high. For ordinary tasks, justify each carry or reject. For plans, reject or halt for the owner. Never publish a plan with an open critical or high. | A blocked plan stays unpublished. After a halt the owner can raise `max_rounds` and resume revision. | — |
| R08 | Instruct planners to check current assumptions, dependencies, contract conflicts, scope and testable exits. Keep independent plan review. | Flag incompatible task contracts before publication. | R02a |
| R12a | Sequence launch, observed completion, pause and resume events on one runner clock. Separate active and waiting time. | Classify an unexplained gap without a recorded pause as unknown. | — |

## 2. Automate bookkeeping and control review and verification costs

| ID | Requirement | Acceptance check | Requires |
|---|---|---|---|
| R04 | Generate briefs, record outcomes and advance job state through repeatable commands. In vendored mode, save through the existing `checkpoint` command and preserve its completion check. | Replay an interrupted transition without duplicating records or losing retries and superseded runs. | R03 |
| R01 | Qualify finding IDs by review path. Track critical, high and explicitly promoted findings. Only a later reviewer or decider may link duplicates after independent review. | Linked reports retain both original citations. | — |
| R09 | Reissue every reviewer role with the same type, focus and its own earlier reviews. Target changes, earlier findings and affected controls. Broaden coverage when boundaries change. | A previously clean role returns on revision and checks the changed boundary. | R01 |
| R11 | Add a short `checks` list to `work.md` with command, revision, outcome and evidence reference. | Passed, failed, blocked and unrun checks remain distinguishable. | — |
| R15 | Let projects schedule checks by phase, set time limits and share a resource lock. | Competing suites run serially. Report lock waits separately from timeouts. A required check cannot silently disappear or pass on timeout. | R11, R12a |
| R12b | Import native usage by job-scoped brief path. Follow supersession renames. Record source, tokens and reported or estimated cost. Mark missing data unknown. | Reimport after a rename counts the original once and keeps a replacement at the old path separate. | R12a |

## 3. Carry obligations and authority across jobs

| ID | Requirement | Acceptance check | Requires |
|---|---|---|---|
| R16 | Define delegated scope and owner-only actions. Keep the owner's rules in `project.md`. Log authority, ruling and rationale in a project-level `decisions.md`, which `checkpoint` also saves. | Missing, ambiguous or out-of-scope authority halts the job for the owner. | — |
| R02b | Use commands to maintain project-level `obligations.md` with citations, severity history, owner, disposition, blocking condition and closure evidence. Store it beside `project.md`, not in `context/`. Extend `checkpoint` to save it. | Completing a task or approving its report leaves the risk open until closure evidence is recorded. | R01, R02a, R04, R16 |
| R05 | Let projects name successor jobs and milestones, including releases. Include applicable open obligations in plans, briefs and handoffs. Surface unassigned items to the owner. | A deferred finding blocks its named milestone until the condition is met. | R02b |
| R06 | Append authorized amendments with scope, superseded instructions and rechecks. Preserve the original plan. | The next brief applies the change and its output confirms it. Urgent changes halt work before safe supersession and reissue. | R04, R16 |

## 4. Recover sessions and measure results

| ID | Requirement | Acceptance check | Requires |
|---|---|---|---|
| R07 | Record the orchestrating session in `job.md`. A different session must obtain owner confirmation that the previous session ended before launching or superseding any run. Reconcile partial work, approvals and next action on takeover. Build on vendored branch and resume checks. Treat a rejected push as a sign that another session may be active. | Elapsed time alone never authorizes takeover. Record confirmation and the new session before acting. | R06 |
| R14 | Compare first-round work, rework, reviews, decisions, verification, waiting, usage and outstanding risks across jobs. | Totals reconcile to source records, show usage coverage and distinguish linked defects from individual reports. | R05, R12b, R15 |
