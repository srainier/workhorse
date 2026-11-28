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
Usage-limit text such as `You've hit your session limit` comes from the binary's strings
(untested). An invalid `--effort` value is **ignored with a warning on stderr and the run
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
| `--safe-mode` | Disable CLAUDE.md, skills, plugins, hooks, MCP and other customizations. Built-in plugins still load **[tested]** |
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
- `git commit` works in an added directory and, in a linked worktree, with
  `<common>/worktrees/<name>`, `<common>/objects`, `<common>/refs` and `<common>/logs`
  writable **[tested]**.
- **`.git/hooks` and `.git/config` are protected only under the working directory.** In a
  repository granted through `allowWrite` they are writable unless you add them to
  `denyWrite` **[tested]**. Under the working directory, `.claude/settings.json`,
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
- With `--setting-sources "" --strict-mcp-config`, planted `CLAUDE.md`, `AGENTS.md`,
  `.claude/settings.json` hooks and `.mcp.json` servers in the working directory, a job
  directory or a repository read by path were not loaded and did not run **[tested]**.
  Built-in plugins (`cc-plugin-agents-md`, `-telemetry`, `-privacy`,
  `-plugin-authoring`, `-easel`) still load; `--safe-mode` drops only `easel`
  **[tested]**. claude.ai connectors are fetched but not attached (`mcp_servers: []`).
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
