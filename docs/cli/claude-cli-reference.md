# Claude Code CLI: autonomous execution and permissions

Reference for macOS / zsh and Bash · November 27, 2026 · checked against Claude Code 2.1.332

Companion to `codex-cli-reference.md`. Items marked **[tested]** were run on this machine.
Everything else comes from `claude --help` or the official documentation (section 6) and
was not run.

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

### Other useful options

| Option | Purpose |
|---|---|
| `--model MODEL` | Alias (`fable`, `opus`, `sonnet`, `haiku`) or full model name |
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
| `--settings FILE_OR_JSON` | Extra settings for this run |
| `--strict-mcp-config` | Only MCP servers given with `--mcp-config` |
| `--safe-mode` | Disable CLAUDE.md, skills, plugins, hooks, MCP and other customizations |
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

- Writes: the working directory, `--add-dir` directories and the temp directory.
- Reads: most of the machine unless denied.
- Network: only allowed domains, through a local proxy.
- `git commit` works in an added directory **[tested]**. The documentation says
  `.git/hooks` and `.git/config` stay write-protected.
- `allowUnsandboxedCommands: false` stops the retry outside the sandbox.
- It cannot start inside another Seatbelt sandbox (see section 5).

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

Without a shell the reviewer cannot run `git diff`; put the diff in the prompt, or add a
sandboxed shell. The review prompt in the Codex reference works unchanged.

## 5. Safety and operational caveats

- `--add-dir` and the working directory are not read boundaries.
- Without `--setting-sources`, `--strict-mcp-config` or `--safe-mode`, a headless run
  inherits your hooks, plugins and MCP servers.
- macOS does not allow one Seatbelt sandbox inside another **[tested with
  `sandbox-exec`]**. So expect a Claude run with its own sandbox to fail inside a Codex
  sandbox (that exact pairing was not run).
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
