---
vendored: true
# authority_pins: {}  # Owner only, project to reviewed rule digest
# owner_approval: null  # One exact pending decision ID
harness_path: ../workhorse
clis: {claude: null, codex: null}
allowed_workspace_roots: []
defaults:
  provider: claude
  review_provider: same
  launch: native
  model: sonnet
  effort: default
  max_rounds: 3
  max_attempts: 2
---

# Native Claude Code only

Paths in this config and project workspace definitions are relative to this data root.
See the repository's HARNESS.md for checkpoint policy.
