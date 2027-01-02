---
# Where the harness repo is checked out. Read only from this file.
# authority_pins: {}  # Owner only, project to reviewed rule digest
# owner_approval: null  # One exact pending decision ID
# owner_approvals: []    # Retain approved request IDs for replay
# owner_withdrawals: []  # Owner-declined request IDs
# delegation_history: [] # Exact delegate event IDs before pin rotation
harness_path: /Users/shane/air/harness
# Where the CLIs are, for CLI runs. Read only from this file. Absolute path, or null to
# look them up on PATH. A Codex orchestrator needs both set (its rule disables PATH lookup).
clis:
  claude: null
  codex: null         # e.g. /Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex
# Directories that may hold workspaces of CLI work runs and of native Codex work runs set to
# `launch: native`. A workspace, and each git directory it needs, must be inside one of them.
# Unset or empty: every such run is refused. Absolute real paths (no ~). Read only from this
# file (spec §9.6).
allowed_workspace_roots: []    # e.g. ["/Users/you/src", "/Users/you/documents-workspace"]
# Defaults for every run unless a project, type or task overrides them (spec §7).
defaults:
  model: sonnet        # flat model: a Claude alias or a Codex name; only used for its provider
  effort: default      # default = pass no effort
  max_rounds: 3
  max_attempts: 2
  # Optional. Shown with their built-in values.
  # provider: orchestrator     # work and decide runs: claude | codex | orchestrator
  # review_provider: other     # reviews: other | same | claude | codex
  #                            # set `same` if you only have one subscription
  # launch: auto               # auto | native | cli
  # claude: {model: sonnet, effort: default}   # per-provider block, wins over flat values
  # codex: {model: default, effort: default}
---

# Harness config

This is your data root. Global context goes in `context/`, your own subagent types in
`types/`, and projects in `projects/`.
