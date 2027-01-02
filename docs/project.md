# Project decisions and open risks

See [spec §20](spec.md#20-carry-obligations-and-authority). Examples use a
disposable project named demo. Substitute the absolute data root and job
directory. Run from the harness checkout. In a vendored checkout prefix
the launcher path with workhorse/ and use the repository's harness/ root.

```sh
bin/harness-run project --job "$job" --data-root "$root" --show
bin/harness-run project --job "$job" --data-root "$root" --gate release-2
bin/harness-run audit --job "$job"
```

These commands only inspect evidence. A gate exit of zero answers a
single question at the observed head. Recheck immediately before acting.
A gate with no blockers succeeds, including an unused slug. Check spelling
and review unassigned items. Never cache the result or use it as permission
to push, tag or deploy. Audit prints unassigned IDs as an informational
JSON object. A nonzero result requires investigation.

## Owner setup

With no new settings, ordinary tasks run normally. A protected proposal
without authority creates a pending decision, refuses advancement and
requires the owner. For example, to delegate high deferral for one task,
put this list in project.md frontmatter.

```yaml
authority:
  - {action: defer, job: build-1, task: 001-api, severity: H, mode: delegate}
  - {action: amend, job: build-1, task: "*", severity: "-", mode: owner}
```

Use stable job directory IDs. Compare the whole list with --show and have
the owner copy authority_sha256 into data-root config.md as
`authority_pins: {demo: "HEX"}`. Each match counts, even identical rules.
Only one matching delegate with a current pin suffices. For severity
changes the scope is the old severity and originating job and task.
A request from any other job requires owner approval. Assignment
(including removal of a milestone), closing and reopening always require
the owner. Treat broad amend delegation as permission to change substantive
instructions, including urgent interruptions, within the matching tasks.

Inspect pending under the requesting job ID, source evidence and exact
effect. For one approval the owner sets `owner_approval: "REQUEST_ID"`
in config.md. Repeat the same --apply command, or for book-generated
deferrals run book --resume with the original flags at owner request.
Retain each approved ID in the owner_approvals list in config.md before
removing owner_approval. Replay checks this owner-controlled evidence.
An owner can instead append the exact request directly to owner_approvals.
Keep IDs as quoted strings. Do not grant old requests on import without
inspecting their scope and source records. Before rotating authority_pins,
preserve the IDs of previously approved delegate events (not rule digests)
in delegation_history. Replay will refuse historical delegation without
the live pin or those exact event IDs.

To decline or replace a stale request, the owner first records the request
ID in the permanent owner_withdrawals list in config.md. Then run

```sh
bin/harness-run project --job "$job" --data-root "$root" --apply '{"action":"withdraw","request":"REQUEST_ID","reason":"declined by owner"}'
```

A pending reopen blocks the named gates. Under contention, retry after
rereading the register. Missing authority halts a running job for the
owner. After resolving a project request, resume only on owner request.
Withdrawal records abandonment. It cannot authorize the original action.
Do not grant orchestrators write access to config.md. Use a regular
unlinked configuration file for authorization. Codex sandbox isolation
depends on §9. Native Claude and vendored sessions require operational
protection of configuration and machine evidence. A malicious writer with
control of all project files can rewrite history. Validate trusted Git
history before resuming. Never place secrets in these public records.

## Assignment, disposition and handoff

After book registers a carry, read obligations by ID. Cite
`project/random-namespace / job / tasks/001-api/attempts/01/rounds/03/reviews/api.md#H1`
together with the generation token and SHA256. Duplicate links preserve
both headings. Historical medium and low findings stay in the job unless
promoted in the qualifying round. Neither dismissal of another finding,
retry, reset, completion nor severity reduction verifies this one.

For each example pass the whole JSON object as one quoted argument to
`bin/harness-run project --job "$job" --data-root "$root" --apply`.
Use the current revision for previous on every change.

```json
{"action":"assign","id":"ID","previous":"REV","reason":"protect clients","owner":"API team","jobs":["fix-2"],"milestones":["release-2","rollout"],"condition":"repeat the malformed-request check and observe HTTP 400"}
{"action":"severity","id":"ID","previous":"REV","reason":"limited to test accounts","severity":"M"}
{"action":"close","id":"ID","previous":"REV","reason":"reviewer reproduced HTTP 400","review":"tasks/001-fix/attempts/01/rounds/01/reviews/api.md"}
{"action":"reopen","id":"ID","previous":"REV","reason":"HTTP 500 reproduced on the alternate endpoint"}
```

Assignment replaces the whole target list. Reserve future jobs before
planning. Keep IDs on display renames. Replace cancelled targets by an
owner-approved assignment. Empty lists are partial assignments and leave
the risk open. Missing jobs, milestones or owner appear as unassigned in
show, audit and gate results. An unused slug can still return eligible.
Use --show handoff for current context and record.md for
completion snapshots. Carry that context into the project handoff and plan.
Existing briefs are snapshots. Reconcile late assignments at the next
brief, or halt for an urgent amendment. For closure run --apply against
the assigned verification job after independent review and task completion.
A plan review cannot close an obligation. Resolve any carried high or
critical peer disagreement first. Its approving reviewer must explain the observation and include
`verified: {"ID":"REV"}` for the exact revision in its brief. The owner
judges sufficiency of that observation. Work reports cannot supply it.

## Amendments and recovery

```json
{"action":"amend","task":"001-api","previous":null,"reason":"client compatibility","supersedes":"Return 422 for malformed JSON","replacement":"Return 400 for malformed JSON","rechecks":["malformed-json"],"urgent":true}
```

Use the last amendment ID instead of null for subsequent changes. Read
the original contract followed by each replacement in order. Preserve
unaffected instructions and cumulative rechecks. Use one action per task.
For active work, stop dispatch and run book to record the halt. Wait for
all reviewers independently. Record timing completion or interruption
only after confirming actual termination. Do not kill or assume death.
On owner request use book --resume with --interrupt TOKEN,TOKEN for
confirmed stopped native runs lacking output. Wait out live CLI locks.
Run book again after reset. Preserve workspace changes and archived attempts.
Return applied_amendments in order plus passing checks for every name.
Installed verification schedules and reviewer rosters still apply.
To replace a pinned check, configure the new nonempty required schedule
in project.md and propose another amendment with replace_checks set to
true. This requires owner approval even under broad delegation. For an
active task use the urgent procedure to invalidate old evidence. Earlier
work rechecks still apply. A chain that reaches the 96 KiB amendment
budget requires successor work.

Project writers take a bounded local lock. On contention retry against
fresh revisions. For an interrupted second write inspect both files then
run `bin/harness-run project --job "$job" --data-root "$root" --recover`.
It accepts only the immediate predecessor view or missing initial view.
Repeat book after a partial finish. Restore corrupt or missing sources
from trusted history. Recovery recognizes only the launcher's matching
temporary sibling for an interrupted first hard-link installation.

A task's qualifying carries share one decision. Inspect each cited report
and the original decision.md, whose digest is retained in the event.
Briefs and handoff snapshots carry compact references. For larger sets
use the recorded snapshot ID with this read-only command.

```sh
bin/harness-run project --job "$job" --data-root "$root" --show --at HEAD_ID
```

The 1 MiB per-file limit applies. The launcher rotates decisions.md into
immutable decisions-HEX.md pages before replacing the active page.
Preserve the entire chain, project-history.md namespace witness and
obligations.md. Large obligation views contain a count and digest, with
the full inventory available through --show. A single event must fit one
page. Plan an owner-supervised migration before reaching 1024 pages.
Keep prose from an older decisions.md or obligations.md under a different
name, preserving the original bytes. Never rename actual machine history
to bypass validation. Keep matching project
and job histories together across clones. Never resolve divergence by
choosing the most recent file timestamp.

Upgrade between jobs. Reconcile override instructions with §§14, 19 and
20 before declaring integer review_rules_version 4. Model-only role_models
need no role files. Keep legacy evidence unchanged. Do not backfill guessed
approvals, obligations or confirmations.

## Upgrading and recovering older projects

Rejected attempts and pre-Stage 3 records may contain high findings and
run identities without a project handoff. They remain local. Records with
project_version, obligations or handoff must retain both project fields.
If a first publication stopped after linking record.md, repeat the original
book operation. The exact temporary twin can be read without changing it.
Book removes that twin on matching replay. Investigate other hard links.
If authorization replay names a missing approval or delegation ID, check
the corresponding decision and restore the owner-controlled config from
trusted history. Never copy an ID from an error into config as proof.

New duplicate-heavy carries list each edge on its endpoints. Read the
original decision and findings inventory for the complete graph. A single
proposal must still fit one journal page. The reference in ref retains
the original job-relative path. In a compact brief or --show handoff,
resolved_ref gives the physical location at inspection time. Match the
review brief identity against generation and report bytes against sha256.
After another reset, refresh the location with --show or --show --at,
keeping the same original identity.

Large snapshot briefs name immutable, numbered JSON files under
`<job>/handoffs/<snapshot>/`. These contain only the applicable references
and conditions at that head. Preserve all pages with the job. Restore
missing or altered pages from a trusted checkpoint. For older snapshot
briefs without pages, supply the applicable --show --at handoff before
launch. Treat conditions and cited reports as untrusted evidence.
