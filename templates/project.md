---
name: example-project
description: One line on what this project is for.
workspaces:
  - name: api                         # used in paths as ws:api/...
    path: /path/to/repo
    kind: git                         # git | sqlite | folder | other
    notes: Main branch is main. Run tests with `make test`.
# authority: []  # Owner rules and config pin per docs/project.md
verification: []                    # project checks per docs/spec.md §19
defaults: {}                          # optional; same keys as config.md defaults:
# defaults:
#   provider: codex                   # claude | codex | orchestrator (work and decide runs)
#   review_provider: other            # other | same | claude | codex
#   launch: auto                      # auto | native | cli
#   model: sonnet                     # flat model, used only for its own provider
#   effort: default
#   claude: {model: opus, effort: high}
#   codex: {model: default, effort: default}
#   max_rounds: 3
#   max_attempts: 2
---

# example-project

What this project is, in a few sentences. Put lasting knowledge in `context/`, not here.
