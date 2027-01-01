---
review_rules_version: 1
name: example-type
description: One line on what this type of run does. The planner reads this to choose types.
model: sonnet                    # flat model; set by a person when defining the type
effort: default
# Optional:
# provider: claude               # claude | codex | orchestrator; for review types also other | same
# launch: auto                   # auto | native | cli
# claude: {model: opus, effort: high}        # used when the run is on Claude
# codex: {model: default, effort: high}      # used when the run is on Codex
---

# Example type

Standing instructions for every run of this type. Write them as you would for a capable
colleague starting cold: what the job is, what good looks like and why, what to avoid.
Runs of this type also follow `harness:docs/runs.md`.

If this specializes a built-in type, say so and point to it, e.g. "Follow
`harness:types/reviewer.md`; in addition…"
