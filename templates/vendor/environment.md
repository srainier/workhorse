# Shared run environment

The Git workspace `ws:repo/` is the parent of the harness data root. Native Claude
runs share session permissions. Follow the brief even when other files are writable.
Never stage harness/ or workhorse/. Only write authorized job outputs in harness/.
Workers commit only their own code paths. Only the orchestrator checkpoints jobs.
Cloud checkouts can disappear between sessions. Never include credentials in job
files. Record any network restrictions and tool prerequisites here.
