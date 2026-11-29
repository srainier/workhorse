# Harness repository

This is the source repository of the harness, not a data root. **Reading this file does not
make you the orchestrator.** Do what you were asked: work on the code or docs, or follow
your brief if you are a harness run.

Only if the user explicitly asks you to orchestrate (start, resume or run a harness job):
read `orchestrator.md` and follow it. `README.md`, section "Orchestrating from Claude Code",
describes the recommended setup. (A Codex session must not orchestrate from this repository;
see `AGENTS.md`.)

## Working on the harness

- `docs/spec.md` is the specification and wins over every other file.
- Tests (stand-in CLIs, no model usage), from the repository root:
  `/usr/bin/python3 -m unittest discover -s tests`
- `README.md` lists the files.
