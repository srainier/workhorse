# Claude Code CLI: autonomous execution and permissions

Reference for macOS / zsh and Bash · November 27, 2026 · checked against Claude Code 2.1.332

> **`-p` means `--print` here.** In Codex, `-p` is `--profile` (a configuration profile), a
> completely different option. Never carry `-p` from one CLI's command line to the other.

Companion to `codex-cli-reference.md`. Items marked **[tested]** were run on this machine
(November 27, 2026; the evidence is in the harness job `20261127-1720-cli-runners`, task
`001-cli-probe`, `output/evidence/`). Everything else comes from `claude --help`, the
binary's own strings or the official documentation (section 6), and was not run.

## 1. Headless execution

`claude -p` (`--print`) runs a prompt non-interactively and exits when the work completes.
Authenticate beforehand (`claude auth login`; check with `claude auth status`).

```bash
# Inline prompt
claude -p "Review the current uncommitted changes."

# Prompt from a Markdown file (piped stdin is capped at 10 MB)
claude -p < prompt.md

# Explicit restrictions. There is no -C flag: change directory first.
(cd /absolute/path/to/repo &&
  claude -p --permission-mode dontAsk --allowedTools "Read" < /absolute/path/to/prompt.md)
```

The working directory is the directory you start in. `--add-dir DIR` adds another
directory Claude may read and edit; it does not load most `.claude/` configuration there.

`-p` skips the workspace trust dialog. Use it only in directories you trust. In this mode,
settings files that fail validation are silently ignored.

### Capture results

```bash
# Final response only
claude -p < prompt.md > result.md

# One JSON object: result, session_id, cost, denials
claude -p --output-format json < prompt.md > result.json

# Event stream (stream-json requires --verbose)
claude -p --output-format stream-json --verbose < prompt.md > events.jsonl

# Constrain the answer to a JSON schema (read .structured_output)
claude -p --output-format json --json-schema "$(cat schema.json)" < prompt.md > result.json
```

`--json-schema` takes the schema text, not a file path. There is no equivalent of Codex's
`-o`; redirect stdout.

Fields seen in the JSON result **[tested]**: `type`, `subtype`, `is_error`, `result`,
`session_id`, `num_turns`, `total_cost_usd` (a client-side estimate), `usage`,
`modelUsage`, `permission_denials`, `stop_reason`, `duration_ms`.

**Exit codes:** 0 on success, non-zero on failure, 143 on SIGTERM. A run can exit 0 with
`is_error: false` although a tool call was denied **[tested]**. Check
`permission_denials` and verify the expected output file yourself.

**Failures [tested]:** not logged in and unknown model both exit 1 and end with a `result`
event that has `"is_error": true` but **`"subtype": "success"`**, plus `terminal_reason:
"api_error"`. Judge success by the exit code and `is_error`, never by `subtype`. The
preceding `assistant` event carries an `error` category (`authentication_failed`,
`model_not_found`; the binary also lists `rate_limit`, `overloaded`, `billing_error`,
`invalid_request`, `server_error`, `max_output_tokens`, `unknown` and others, untested).
A real usage-limit stop looked the same: exit 1, `is_error: true`, `subtype: "success"`,
result text `You've hit your 5-hour limit · resets … · out of usage credits` **[tested,
observed once]**; other forms such as `You've hit your session limit` come from the
binary's strings (untested). Invalid sandbox settings instead end with a `result` of
`subtype: "error_during_execution"` **[tested]**. An invalid `--effort` value is **ignored with a warning on stderr and the run
succeeds (exit 0)** [tested], so validate efforts before calling.

### Stream events (`--output-format stream-json --verbose`) [tested]

One JSON object per line, written live as the run progresses:

| `type` (`subtype`) | Content |
|---|---|
| `system` (`init`) | `cwd`, `tools`, `mcp_servers`, `model`, `permissionMode`, `plugins`, `apiKeySource` |
| `assistant` | `message.content[]`: `tool_use` (`name`, `input.command`, `input.description`), `text`, `thinking`; `error` on API failures |
| `user` | `tool_result` (`content`, `is_error`) |
| `rate_limit_event` | `rate_limit_info` (`status`, `resetsAt`, `rateLimitType`, utilization) |
| `system` (`task_started`, `task_notification`, `thinking_tokens`) | progress |
| `result` | last line: `subtype`, `is_error`, `result` (final text), `permission_denials`, `num_turns`, `terminal_reason`, `usage`, `modelUsage` |

`assistant` `tool_use` and `text` make a good one-line "latest activity".

### Other useful options

| Option | Purpose |
|---|---|
| `--model MODEL` | Alias (`fable`, `opus`, `sonnet`, `haiku`) or full model name. Without it (and with `--setting-sources ""`) a Pro account ran `claude-sonnet-5-5` **[tested]** |
| `--effort LEVEL` | `low`, `medium`, `high`, `xhigh`, `max`; availability depends on the model. Omit for the default |
| `--add-dir DIR` | Additional readable and editable directory |
| `--output-format` | `text`, `json`, `stream-json` |
| `--json-schema SCHEMA` | Structured final response |
| `--append-system-prompt TEXT` | Add standing instructions |
| `--tools LIST` | Which built-in tools exist (`""` for none) |
| `--max-turns N` | Limit agentic turns (documented; not listed in this version's `--help`) |
| `--max-budget-usd N` | Stop at an estimated spend; it can overshoot |
| `--no-session-persistence` | Don't save the session |
| `--session-id UUID` | Choose the session ID up front |
| `--setting-sources LIST` | Which of `user,project,local` settings to load (`""` for none) |
| `--settings FILE_OR_JSON` | Extra settings for this run. Inline JSON works **[tested]**; text that isn't valid JSON is taken as a file path relative to the working directory |
| `--strict-mcp-config` | Only MCP servers given with `--mcp-config` |
| `--safe-mode` | Disable CLAUDE.md, skills, plugins, hooks, MCP and other customizations. Built-in plugins still load **[tested]**; no difference from `--setting-sources "" --strict-mcp-config` was shown |
| `--debug-file PATH` | Write a debug log (settings, plugins, hooks, MCP, shell snapshot) |
| `--bare` | Minimal mode. Needs `ANTHROPIC_API_KEY` or `apiKeyHelper`; a subscription login is not read |
| `--restricted` | Remove code-running tools and ignore user/project/local settings |
| `-w`, `--worktree` | Run in a new git worktree |

```bash
# Resume the most recent session in this directory
claude -p --continue "Review the remediation."

# Resume a specific session
claude -p --resume SESSION_ID "Review the remediation."
```

In scripts, prefer an explicit session ID. Pass permission flags again when resuming.

### Long runs and background work

A `-p` run waits for background commands and subagents it started. By default it gives up
after 10 minutes of continuous idle waiting on some kinds of background work; set
`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` (`0` for no cap). Running background shell
commands are not subject to that cap.

## 2. Permissions and sandbox

Two separate layers. **Permission rules** decide which tool calls run. The **Bash
sandbox** limits what shell commands can touch at the operating-system level. The sandbox
does not cover the Read, Edit and Write tools, hooks or MCP servers. It is off by default.

### Permission modes (`--permission-mode`)

| Mode | In `-p` |
|---|---|
| `manual` (`default`) | Anything needing approval is denied unless a rule or handler approves it. Starting mode for `-p` since 2.1.302 |
| `acceptEdits` | Also auto-approves edits and simple file commands (`mkdir`, `mv`, `cp`, `rm`, `sed` …) in the working directories |
| `dontAsk` | Only pre-approved calls; the rest are denied. Intended for CI |
| `plan` | Read-only exploration |
| `auto` | A classifier reviews actions; blocked ones don't run |
| `bypassPermissions` | Skips checks. Isolated environments only |

`--permission-prompts none` states that nobody can answer: what would prompt is denied and
the run continues.

### Rules

```bash
--allowedTools "Read" "Bash(git diff *)" "Edit(//absolute/dir/**)"
--disallowedTools "WebFetch" "Bash(rm *)"
```

- Deny beats ask, which beats allow.
- Path prefixes: `//` absolute, `~/` home, `/` project root, none or `./` current directory.
- `Edit(...)` rules govern the file-editing tools, including Write.
- **An unscoped `--allowedTools Write` or `Edit` lets the file tools write anywhere, even
  with the Bash sandbox on [tested].** To confine them, scope the rule, or use
  `acceptEdits` without allowing those tools at all.
- Bash rules are not a security boundary. Use the sandbox.

### Bash sandbox (Seatbelt on macOS)

```json
{
  "sandbox": {
    "enabled": true,
    "failIfUnavailable": true,
    "autoAllowBashIfSandboxed": true,
    "allowUnsandboxedCommands": false,
    "filesystem": { "allowWrite": [], "denyWrite": [], "denyRead": [] },
    "network": { "allowedDomains": [] }
  }
}
```

- Writes: the working directory, `--add-dir` directories, `filesystem.allowWrite` paths
  and the sandbox's own temp dir `/tmp/claude-<uid>` (set as `TMPDIR` inside the sandbox).
  The rest of `/tmp`, the outer `$TMPDIR` (`/var/folders/...`), home, `~/.claude` and
  `~/.claude.json` are not writable **[tested]**.
- A single file can be listed in `allowWrite`; direct writes and a rename onto it work, its
  directory stays closed **[tested]**.
- `filesystem.denyWrite` takes precedence over `allowWrite` **[tested]**.
- Reads: most of the machine unless denied.
- Network: only allowed domains, through a local proxy. With none listed, `curl` is denied
  **[tested]**.
- Hard links to files outside the writable paths are refused **[tested]**.
- A symlinked `allowWrite` root (or one with a symlinked parent) grants nothing, neither
  the link target nor the original; swapping a root for a symlink mid-run also grants
  nothing **[tested]**.
- The same holds for a **single-file** `allowWrite` entry. Planted as a symlink before the
  start (to an existing or a dangling target), or swapped in between two tool calls, the
  Bash write fails with `operation not permitted`, and the Write tool refuses with
  `Refusing to write …: it is a symbolic link` **[tested]**. Read follows the link.
- The agent **can** leave a symlink at a granted single-file path (`ln -s` plus `mv` from
  another writable directory, `rm` then `ln -s`, `ln -sf`) **[tested]**. Whoever reads that
  file afterwards must check it with `lstat`, open it without following links, and treat
  anything but a regular file as a failure.
- `git commit` works in an added directory and, in a linked worktree, with
  `<common>/worktrees/<name>`, `<common>/objects`, `<common>/refs` and `<common>/logs`
  writable **[tested]**.
- **`.git/hooks` and `.git/config` are protected only under the working directory** (for
  the Bash sandbox). In a repository granted through `allowWrite` they are writable to
  Bash unless you add them to `denyWrite` **[tested]**. That `.git/config` is protected
  when the working directory is itself a repository is documented, not tested here (the
  working-directory probe wrote only `.git/hooks`, in a directory that was not a
  repository). The pointer-file redirect below was also not tried with a repository as
  the working directory, which is how the "Autonomous developer" example runs.
- **The Edit and Write tools refuse every path under `.git`** as "a sensitive file",
  including `.git/info/...`, which no rule denies, and a worktree's `.git` file. With
  `--permission-prompts none` this needs approval and is denied automatically, even with
  an `Edit(//<repo>/**)` allow rule. It was shown for `commondir` (new and existing),
  `worktrees/<n>/commondir` and `gitdir`, `config.worktree`, `config`, `hooks/pre-commit`
  and `<wt>/.git`. New files were tried with Write. Existing files were tried with Edit
  after a Read, and for `commondir`/`gitdir` with Write after a Read too **[tested]**. So for the file tools the boundary
  under `.git` is this built-in rule. The Bash routes need the `denyWrite` entries below.
- **Denying `hooks` and `config` is not enough** **[tested]**. With them in `denyWrite`,
  renaming them, renaming a file onto them, `git config`, and renaming `.git` or the common
  directory are all denied. But the agent can still create `<repo>/.git/commondir`, rewrite
  `<common>/worktrees/<name>/commondir`, or rewrite a linked worktree's `<wt>/.git` file.
  Each points git at a fake common directory with the agent's own `config` and hooks, and a
  later unsandboxed `git commit` ran the planted hook. Also deny
  `<repo>/.git/commondir`, `<common>/worktrees/<name>/commondir`,
  `<common>/worktrees/<name>/gitdir` and `<wt>/.git` **[tested]**.
- **Other worktrees and `config.worktree` open the same hole** **[tested]**. In a repository
  whose whole `.git` is granted, the agent can rewrite `.git/worktrees/<other>/commondir`
  of any *other* linked worktree. With `extensions.worktreeConfig` set, it can also create
  `.git/config.worktree`, `.git/worktrees/<other>/config.worktree` or, for a linked-worktree
  workspace, `<common>/worktrees/<name>/config.worktree`, with `core.hooksPath`. A later
  unsandboxed commit in that worktree ran the planted hook. It can also rename
  `.git/worktrees/<other>` away and recreate it with a planted `commondir`. Deny these as
  well:
  - `<repo>/.git/config.worktree`;
  - for every entry `<repo>/.git/worktrees/<n>/`: `commondir`, `gitdir` and
    `config.worktree`;
  - for a linked-worktree workspace: `<common>/worktrees/<name>/config.worktree`.
  An entry for a path that doesn't exist yet blocks its creation, including by rename.
  Denying a file inside `worktrees/<n>/` also blocks renaming `worktrees/<n>` and
  `worktrees`. With the full list every route tried was refused, commits in both repo
  kinds still worked, and no hook fired **[tested]**. The list must be built from a
  directory listing of each `worktrees/` before every run. Worktrees the agent adds during
  the run are not covered.
- The rest of `.git` stays writable (submodules, `info/`, objects and refs were not
  probed), so treat git run later in such a repository, outside a sandbox, as running code
  the agent may have planted.
- Under the working directory, `.claude/settings.json`,
  `.claude/settings.local.json`, `.mcp.json`, `.git/hooks` and `.zshrc` are write-protected,
  but `CLAUDE.md` and new files in `.claude/` are writable **[tested]**.
- `allowUnsandboxedCommands: false` stops the retry outside the sandbox. A Bash call with
  `dangerouslyDisableSandbox: true` still runs sandboxed **[tested]**.
- `failIfUnavailable: true`:
  - Invalid sandbox settings make the run refuse to start (exit 1, stderr `sandbox required
    but unavailable: ... failed validation`) **[tested]**. Unknown keys are ignored.
  - Inside another Seatbelt sandbox, Claude still starts, but every Bash command fails with
    `sandbox_apply: Operation not permitted` (exit 71) and is not retried unsandboxed
    **[tested]**.
- The temp dir can't usefully be closed. `denyWrite` on `/tmp/claude-<uid>` makes every
  Bash call report an error (Claude's cwd tracking file), and `CLAUDE_CODE_TMPDIR` moves
  Claude's own state but not the sandbox's `TMPDIR` **[tested]**. Expect all sandboxed runs
  of one user to share a writable `/tmp/claude-<uid>`.
- The Bash tool snapshots `~/.zshrc` into every session, sandboxed or not **[tested, debug
  log]**.
- Unix-socket connects to a socket served by an unsandboxed process (under home or under
  `/tmp`) are denied with `Operation not permitted` **[tested, read-only reviewer
  command]**. A socket under the writable `/tmp/claude-<uid>` was not tried.

Read-only reviewer with a sandboxed shell (Edit/Write absent, Bash confined by the OS)
**[tested]**:

```bash
(cd "$WORKDIR" && claude -p --output-format stream-json --verbose --no-session-persistence \
  --setting-sources "" --strict-mcp-config \
  --permission-mode dontAsk --tools Read,Grep,Glob,Bash --allowedTools Read Grep Glob Bash \
  --settings '{"sandbox":{"enabled":true,"failIfUnavailable":true,"autoAllowBashIfSandboxed":true,"allowUnsandboxedCommands":false}}' \
  < "$PROMPT" > events.jsonl)
```

It can run `git -C "$REPO" diff|log|show` and read files, but can't write the repository,
including through `git diff --output=` or `git commit`. Only the working directory and
`/tmp/claude-<uid>` stay writable. A control run with `"enabled": false` performed every one
of those writes, so the sandbox is what stops them.

### Reusable profiles

Claude Code has no `--profile`. Keep one settings file per role and pass it with
`--settings`, plus the mode and rule flags.

**`~/.claude/profiles/sandboxed.json`**: the `sandbox` block above.

```bash
SANDBOXED="$HOME/.claude/profiles/sandboxed.json"

# Autonomous developer: edits and shell confined to the working and added directories
(cd "$REPO" && claude -p --settings "$SANDBOXED" --setting-sources "" --strict-mcp-config \
  --permission-mode acceptEdits --permission-prompts none --allowedTools "Read" \
  < "$PROMPT")                                                            # [tested]

# Reviewer: no editing tools and no shell
(cd "$REPO" && claude -p --setting-sources "" --strict-mcp-config \
  --tools "Read,Grep,Glob" --permission-mode dontAsk --allowedTools "Read" "Grep" "Glob" \
  < "$PROMPT")
```

Settings also load from managed policy, `~/.claude/settings.json`,
`.claude/settings.json` and `.claude/settings.local.json`. A deny at any level wins.

## 3. Interactive sessions

```bash
claude --permission-mode plan
claude --permission-mode plan "Review the current changes."
claude --settings ~/.claude/profiles/sandboxed.json
```

| Slash command | Purpose |
|---|---|
| `/permissions` | View and edit rules |
| `/sandbox` | Configure the Bash sandbox |
| `/status` | Session settings |
| `/model` | Model selection |
| `/code-review` | Built-in review |
| `/help` | All commands |

## 4. Use case: independent code reviewer

```bash
REPO="$HOME/projects/my-project"
PROMPT="$HOME/reviews/review-prompt.md"
REPORT="$HOME/reviews/review.md"

(cd "$REPO" && caffeinate -i claude -p \
  --setting-sources "" --strict-mcp-config \
  --tools "Read,Grep,Glob" --permission-mode dontAsk --allowedTools "Read" "Grep" "Glob" \
  < "$PROMPT" > "$REPORT" 2> "$REPORT.log")
```

Without a shell the reviewer cannot run `git diff`; put the diff in the prompt, or use the
sandboxed-shell reviewer in section 2 **[tested]**. The review prompt in the Codex
reference works unchanged.

## 5. Safety and operational caveats

- `--add-dir` and the working directory are not read boundaries.
- Without `--setting-sources`, `--strict-mcp-config` or `--safe-mode`, a headless run
  inherits your hooks, plugins and MCP servers.
- With `--setting-sources "" --strict-mcp-config` **[tested, with a control run without
  the flags]**:
  - Working-directory `.claude/settings.json` hooks, `.mcp.json` servers (with
    `enableAllProjectMcpServers`) and `CLAUDE.md` don't load. Without the flags, all three
    loaded or ran.
  - Account skills (`anthropic-skills:*`) and claude.ai connectors are not attached.
    Without the flags they are.
  - Settings files in a job directory or repository outside the working directory, and a
    nested `CLAUDE.md` beside a file read by path, did not load **with or without** the
    flags in `-p` mode. The flags are not what stops them.
  - Hooks given in `--settings` and servers given with `--mcp-config` **still run** with
    these flags. Pass neither if the run must be isolated.
  - About 18 bundled skills (`code-review`, `simplify`, `loop`, `schedule`, `claude-api`,
    `run`, …) remain. `~/.claude/skills` is still scanned; whether a user skill there
    loads is untested (none existed). User-level hooks, plugins and MCP servers are
    untested (the user config had none).
  - `init` still reports `memory_paths.auto` (`~/.claude/projects/<cwd>/memory/`), and the
    directory is created even with `--no-session-persistence`. The debug log says project
    memory is off.
  - Built-in plugins `cc-plugin-agents-md`, `-telemetry`, `-privacy` and
    `-plugin-authoring` always load. `cc-plugin-easel` appeared in some runs and not
    others with the same flags, so its absence is not evidence of what `--safe-mode` does.
- In `-p` runs with `haiku` the Bash tool refused a foreground `sleep 25` ("Blocked:
  standalone sleep 25 ...") and suggested a background command, while `sleep 5` and
  `sleep 6` ran **[observed]**. Where the limit lies was not tested.
- macOS does not allow one Seatbelt sandbox inside another **[tested with
  `sandbox-exec`]**. A Claude run with its own sandbox inside a Codex sandbox starts, but
  its sandboxed Bash commands fail (exit 71) **[tested]**.
- Inside Codex's `workspace-write` sandbox with network off, `claude` reports that it is
  not logged in. With network on it works **[tested]**.
- Avoid `--dangerously-skip-permissions` outside an isolated environment.
- For scripts on a subscription, `claude setup-token` creates a long-lived token.

## 6. Official documentation

- [Headless mode](https://code.claude.com/docs/en/headless)
- [CLI reference](https://code.claude.com/docs/en/cli-reference)
- [Permission modes](https://code.claude.com/docs/en/permission-modes)
- [Permissions](https://code.claude.com/docs/en/permissions)
- [Sandboxing](https://code.claude.com/docs/en/sandboxing)

Local checks:

```bash
claude --version
claude --help
claude auth status
claude mcp list
```

### Workhorse decision boundary

Project decisions (§20) cannot expand provider access, sandbox grants,
workspace allowlists or trusted suites. Stop new dispatches on an urgent
amendment. Preserve process evidence until the supervisor reports exit.
