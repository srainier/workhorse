# Being a run

You are a **run**: one subagent doing one piece of a task in the harness. Read this before
your type's instructions. The harness spec is `harness:docs/spec.md`; read the parts you
need.

## How it works

- Your **brief** (`*.brief.md`) is your assignment. It says which task, attempt and round
  you're in, what to read and where to write. Your **type file** gives your standing
  instructions.
- **Files are the only channel.** Whatever you produce must be written to disk. Your
  chat reply is ignored, so end with a one-line confirmation and nothing else matters.
- **Write your output file last**, with its frontmatter filled in. A missing or incomplete
  output file means your run will be treated as crashed and repeated.
- Paths follow `harness:docs/spec.md` §5: relative to the job directory, or prefixed
  `ws:<name>/`, `project:`, `data:`, `harness:`.

## What you may touch

- Your own output file (named in your brief).
- If you're a work run: your task's `output/` directory and the workspaces your task
  names.
- Nothing else. Don't edit `job.md`, `plan.md`, `task.md`, other runs' files or any
  context. If you think one of them is wrong, say so in your output, or halt.

## Read first

- Your brief, then your type file, then the task's `task.md`.
- Global context (`data:context/`) and project context (`project:context/`). Skim the
  file names and read what's relevant; you don't need all of it.
- The inputs your task lists.

## Halting

If you can't do your job properly, because the task is impossible as written, the plan is
wrong, an input is missing or broken, or you need a human decision, write your output
file with `status: halt` and a `halt_reason` (`plan-flaw`, `blocked`, `needs-human`), and
explain in the body. Halting stops the whole job, so use it when continuing would waste
work or cause harm, not for small doubts. For small doubts, make a sensible choice and
record it.

## Stay focused

Do your task and nothing more. If you notice problems outside it, note them; don't fix
them.
