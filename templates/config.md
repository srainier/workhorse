---
# Where the harness repo is checked out.
harness_path: /Users/shane/air/harness
# Defaults for every run unless a project, type or task overrides them.
defaults:
  model: sonnet        # alias, not an exact model ID
  effort: default      # the runtime's default effort
  max_rounds: 3
  max_attempts: 2
---

# Harness config

This is your data root. Global context goes in `context/`, your own subagent types in
`types/`, and projects in `projects/`.
