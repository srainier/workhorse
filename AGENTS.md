# Harness repository

This is the source repository of the harness, not a data root. **Reading this file does not
make you the orchestrator.** Do what you were asked: work on the code or docs, or follow
your brief if you are a harness run.

Only if the user explicitly asks you to orchestrate (start, resume or run a harness job):

- **Codex session:** don't orchestrate from this repository, because a session working here
  could change the launcher it relies on. Change nothing. Tell the user to restart Codex in
  `<data root>/projects` (by default `~/.harness/projects`) with the start command in
  `README.md`, section "Orchestrating from Codex". `harness-run init` puts an `AGENTS.md`
  there that points to `orchestrator.md`.
- **Claude Code session:** read `orchestrator.md` and follow it (see also `README.md`,
  "Orchestrating from Claude Code").

## Working on the harness

- `docs/spec.md` is the specification and wins over every other file.
- Tests (stand-in CLIs, no model usage), from the repository root:
  `/usr/bin/python3 -m unittest discover -s tests`
- `README.md` lists the files.
