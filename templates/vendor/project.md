---
name: "<project>"
description: Work on <project> in this repository.
workspaces:
  - name: repo
    path: ".."
    kind: git
    notes: >-
      The repository root (parent of the data root). <scope>
      Never change harness/ or workhorse/ as workspace content.
      Stage and commit only your own code paths on the current branch.
      Never push, switch or create branches, or rewrite history.
# authority: []  # Owner rules and config pin per docs/project.md
verification: []                    # project checks per docs/spec.md §19
defaults: {}
role_models: {}
---

# <project>

## Scope

<scope> Use `ws:repo/` for paths from the root. Inspect decisions with project --show.

## Build and verification

Document setup and build commands, quick checks during development, the standard
suite before handoff and longer release gates. Include timings and concurrency limits.

## Handoff

After an interruption, resume from job.md and the latest task record. Keep optional
project-wide notes on open decisions and upcoming work in handoff.md.
