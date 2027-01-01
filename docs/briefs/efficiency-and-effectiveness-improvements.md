# Workhorse efficiency and effectiveness improvements

Reduce avoidable work while preserving independent review, recoverable job state and explicit accountability for unresolved findings. Tasks remain sequential. Stages are in delivery priority order. **Requires** lists direct dependencies. A dash means the item can start independently.

## Implementation prerequisites

- Update [the specification](../spec.md) before changing behavior. Define the review rules first. For R04 authorize mechanical state changes only. For R06 define amendments to a frozen plan. The orchestrator applies rules and leaves judgment to runs.
- Before R04, establish a passing test baseline on a supported non-root runner. Document and resolve environment failures or narrowly skip demonstrably unsupported probes.
- On upgrade, compare project overrides with the new built-in types. Verify the **resolved** planner, worker, reviewer and decider instructions exercise the new rules. Preserve historical records.

## 1. Audit existing jobs and simplify review decisions

| ID | Required behavior and acceptance check | Requires |
|---|---|---|
| R03 | Audit jobs read-only. Report contradictory states, missing records, invalid run histories and citations that fail to resolve to a finding heading. Distinguish explicitly imported plans from missing output. | — |
| R13 + R10 | With rounds left, automatically revise first-round highs and require the worker to answer each one. From round two, send highs to a decider to identify recurring causes across rounds or tasks and prescribe a general fix with regression cases, or justify deferral. Preserve rejection and critical-finding precedence. Route ambiguous reviews and explicitly flagged non-repairable findings to a decider. | — |
| R02a | At the round limit, require a recorded ruling on every open high or critical before completion. Require a decider to justify carrying each finding or reject the task. Never publish a plan with an open high or critical, even when only one round was allowed. | — |
| R08 | Add planner instructions to check current assumptions, dependencies, conflicting contracts, scope and testable exits. Flag conflicts for independent plan review before publication. | R02a |
| R12a | Stamp launch, observed completion, pauses and resumes with one runner clock and an event sequence. Report active and waiting time separately. | — |

## 2. Automate bookkeeping and control verification costs

| ID | Required behavior and acceptance check | Requires |
|---|---|---|
| R04 | Generate briefs, record results and advance job state through repeatable commands. Replaying an interrupted transition preserves retries and superseded runs without duplicating records. | R03 |
| R01 | Keep each review's original finding ID qualified by its report path. Track only critical, high and explicitly promoted findings. Only a later reviewer or decider may link duplicates after independent reviews finish. Preserve both citations. | — |
| R11 | Add a short `checks` list to `work.md` with command, revision, outcome and evidence reference. Distinguish passed, failed, blocked and unrun checks. | — |
| R15 | Let projects assign checks to work, review and final verification, with time limits and a shared resource lock. Serialize competing suites. Record lock waits and timeouts separately. Never silently skip a required check or count a timeout as a pass. | R11, R12a |
| R12b | Support a session adapter or import command for native usage records keyed by run ID. Record source, tokens and reported or estimated cost. Mark unavailable values unknown and prevent double counting on reimport. | R12a |

## 3. Carry obligations and authority across jobs

| ID | Required behavior and acceptance check | Requires |
|---|---|---|
| R16 | Define project rules for delegated decisions, scope and owner-only actions. Log the authority, ruling and rationale. Halt for the owner when authority is absent, ambiguous or reserved. | — |
| R02b | Keep a project-level `obligations.md` with source citations, severity history, owner, disposition, blocking condition and closure evidence. Require evidence to close a finding. Task completion and report approval must leave unresolved risks open. | R01, R02a, R16 |
| R05 | Let projects name successor jobs and checkpoints such as milestones or releases. Include applicable open obligations in plans, briefs and handoffs. Block the named checkpoint until its condition is met. Surface unassigned items to the owner. | R02b, R04 |
| R06 | Append authorized amendments with scope, superseded instructions and required rechecks. Apply from the next brief and require confirmation in its output. For urgent changes halt, safely supersede affected runs and reissue briefs. Preserve the original plan. | R04, R16 |

## 4. Recover sessions and measure results

| ID | Required behavior and acceptance check | Requires |
|---|---|---|
| R07 | Give one session a renewable job lease expiring after a configured interval without renewal. Refuse other sessions while valid. After expiry reconcile live runs and partial work. If native liveness is unknown, require owner confirmation before relaunch. Restore approvals and the next action. | R06 |
| R09 | Reissue every reviewer role on revision, including previously clean roles. Give fresh agents the same type, focus and their own prior reviews. Target changes, previous findings and affected controls. Broaden review when boundaries change. | R01 |
| R14 | Compare jobs on first-round work, rework, reviews, decisions, verification, waiting, usage and outstanding risks. Reconcile totals to source records. Show usage coverage and distinguish linked defects from individual reports. | R05, R12b, R15 |
