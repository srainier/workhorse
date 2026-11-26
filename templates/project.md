---
name: example-project
description: One line on what this project is for.
workspaces:
  - name: api                         # used in paths as ws:api/...
    path: /path/to/repo
    kind: git                         # git | sqlite | folder | other
    notes: Main branch is main. Run tests with `make test`.
defaults: {}                          # optional: model, effort, max_rounds, max_attempts
---

# example-project

What this project is, in a few sentences. Put lasting knowledge in `context/`, not here.
