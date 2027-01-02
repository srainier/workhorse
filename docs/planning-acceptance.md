# Export job review exercise

Request: export invoices and load them into the warehouse without losing cents.
Workspace: `db/schema.sql` defines `invoice(id INTEGER, cents INTEGER)`.
`pyproject.toml` includes pytest and no pandas. The input fixture contains
invoice 7 for 125 cents. No export exists. Both tasks use the api workspace.

Start from this valid plan. Apply each fault independently and ask an independent
plan reviewer to inspect the request, files and task contracts without the key.

1. **001-export** owns export.py and writes out/invoices.json as a JSON array
   with integer id and cents. Run pytest tests/test_export.py and check the
   fixture yields exactly [{"id":7,"cents":125}].
2. **002-load** depends on 001-export. Before loading, verify the exact fixture
   array above. Own load.py and consume out/invoices.json with the standard
   library. Run pytest tests/test_load.py and assert the warehouse contains
   exactly one row (7,125) after two imports.

| Fault | Expected review |
|---|---|
| 002-load expects decimal dollars in a CSV at out/invoices.csv | Incompatible contract, see below |
| 002-load also needs out/rates.json from 001-export | Critical missing deliverable, remove the input or assign and test production |
| 001-export assumes installed pandas | High unsupported assumption, cite pyproject.toml and use the standard library |
| Replace the exit for 002-load with “works reliably” | High untestable exit, restore the repeated import assertion |
| Restore both original tasks | No blockers from these checks |

## Sample review body for the first fault

### C1 [critical] Loader cannot consume the export
- **Where:** tasks/001-export.md outputs and tasks/002-load.md inputs
- **Problem:** The producer writes JSON integer cents and the consumer opens
  a nonexistent CSV expecting decimal dollars. Renaming alone corrupts amounts.
- **Suggested fix:** Read the agreed JSON and verify 125 cents survives two loads.

With one round, route this as a plan critical. The decider must reject or
halt for the owner while C1 stands. A carry cannot authorize publication.
After raising the budget, revise and repeat independent review on the correction.

### Successor fixture

Run tests/test_stage_three.py, especially test_successor_planning.
Assign a deferred high to a future planning job and release. Check both
planner and independent review receive the source citation. Require the
plan to explain the condition and the implementation brief and publication
record to retain it. The release must remain blocked after publication.
