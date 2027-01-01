# Review severity

Every reviewer labels every finding with one of four severities. The orchestrator moves
tasks forward using these labels and the rules in §14, so they have to mean the same thing to every
reviewer. When unsure between two levels, choose the lower one and explain why in the
finding.

| Severity | Means | Holds up the task? |
|---|---|---|
| **critical** | Must fix. The work is wrong, unsafe or fails the task's goal or its "done when" criteria. | Yes |
| **high** | Should fix. A real problem that makes the work noticeably worse, but it still meets its goal. | Yes on round one with budget unless flagged. See §14 for exceptions |
| **medium** | Nice to have. A clear improvement that isn't needed. | No |
| **low** | Nitpick. Style, wording, personal preference. | No |

## Examples

**critical**
- Code: a SQL query built from user input with string concatenation; tests fail; a
  required output file is missing.
- Plan: a task needs an input that no earlier task produces; the plan doesn't cover part of
  the request.
- Writing: a factual claim that's wrong and that the conclusion depends on.

**high**
- Code: an error path that swallows exceptions silently; an obvious N+1 query on a hot path.
- Plan: a task too big for one focused session; a coding task with no reviewer.
- Writing: a section that's confusing enough that readers will likely misread it.

**medium**
- Code: a helper that duplicates an existing utility; missing tests for an edge case that's
  unlikely in practice.
- Plan: two small tasks that could reasonably be merged.

**low**
- Naming, formatting, comment wording, ordering of sections.

## Not severities

- **Rejecting** is not a severity. It's a verdict for work that further rounds can't save
  (see `reviewer` type). Don't mark everything critical instead of rejecting.
- **Out of scope** observations (problems outside what the task was asked to do) go in a
  separate *Notes* section, not as findings.
