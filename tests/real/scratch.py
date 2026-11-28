"""Shared helpers for the opt-in real-CLI scripts in tests/real/ (not part of the default
test run: they use model usage). They build a scratch layout outside temporary directories,
build a command with the launcher's own code, and run it in the foreground.

Never run these with any --dangerously-* flag or danger-full-access; the launcher refuses
to build such a command anyway.
"""
import json
import os
import pwd
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(REPO, "lib"))

from harness_run import anchors, commands, launch  # noqa: E402

HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
CLAUDE = os.path.join(HOME, ".local", "bin", "claude")
CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
JOB_ID = "20261127-2300-real"
TASK = "001-real"
ROUND = "tasks/%s/attempts/01/rounds/01" % TASK


def git(*args, cwd=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": HOME, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null"}
    return subprocess.run(["/usr/bin/git"] + list(args), cwd=cwd, env=env, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True).stdout


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
    return path


def front(fields, body):
    lines = ["%s: %s" % (k, json.dumps(v)) for k, v in fields.items()]
    return "---\n%s\n---\n\n%s" % ("\n".join(lines), body)


class Layout:
    """<base>/data (data root), <base>/ws (a git repo), one project, job and task."""

    def __init__(self, base, clis=None):
        if os.path.exists(base):
            shutil.rmtree(base)
        self.base = base
        self.root = os.path.join(base, "data")
        self.ws = os.path.join(base, "ws")
        self.job = os.path.join(self.root, "projects", "demo", "jobs", JOB_ID)
        self.round = os.path.join(self.job, ROUND)
        clis = clis or {"claude": CLAUDE, "codex": CODEX}
        write(os.path.join(self.root, "config.md"),
              front({"harness_path": REPO, "clis": clis,
                     "allowed_workspace_roots": [os.path.realpath(base)], "defaults": {}},
                    "Config.\n"))
        write(os.path.join(self.root, "projects", "demo", "project.md"),
              front({"name": "demo", "workspaces": [
                  {"name": "ws", "path": self.ws, "kind": "git"}], "defaults": {}}, "P.\n"))
        write(os.path.join(self.job, "tasks", TASK, "task.md"),
              front({"id": TASK, "type": "worker", "workspaces": ["ws"],
                     "reviewers": [{"name": "review", "type": "reviewer", "focus": "x"}]},
                    "# Task\n\nA real-CLI check of the launcher's commands.\n"))
        os.makedirs(os.path.join(self.round, "reviews"))
        os.makedirs(self.ws)
        git("init", "-q", self.ws)
        git("config", "user.email", "test@example.com", cwd=self.ws)
        git("config", "user.name", "Test", cwd=self.ws)
        write(os.path.join(self.ws, "file.txt"), "one\n")
        git("add", "file.txt", cwd=self.ws)
        git("commit", "-q", "-m", "First commit", cwd=self.ws)

    def brief(self, kind, provider, body, model="default", effort="default"):
        name, sub = {"work": ("work", ""), "decide": ("decision", "")}.get(kind, ("review", "reviews/"))
        output = "%s/%s%s.md" % (ROUND, sub, name)
        fields = {
            "run": kind, "job": JOB_ID, "task": TASK, "attempt": 1, "round": 1,
            "reviewer": "review" if kind == "review" else None,
            "type_file": "harness:types/worker.md", "provider": provider, "model": model,
            "effort": effort, "launch": "cli", "launch_reason": "provider-differs",
            "output": output, "output_mode": "write" if kind == "work" else "return",
            "started": "2026-11-27T23:00",
        }
        return write(os.path.join(self.job, output.replace(".md", ".brief.md")),
                     front(fields, "# Brief\n\n" + body))

    def plan(self, brief, no_path_lookup=True, run_id=None):
        argv = ["--data-root", self.root] + (["--no-path-lookup"] if no_path_lookup else [])
        args = anchors.parse_launch_args("run", argv + [brief])
        return launch.prepare(args, brief, run_id=run_id)


def run_plan(plan, out_dir, stdin=None, argv=None, label="run", before=None):
    """Run a plan's command in the foreground (as `harness-run run` will), saving the
    command, events and stderr under out_dir. Returns (exit code, events, stderr)."""
    os.makedirs(out_dir, exist_ok=True)
    argv = plan.argv if argv is None else argv
    stdin = plan.stdin if stdin is None else stdin
    assert not commands.forbidden_in(argv), "forbidden flag"
    commands.create_run_directories(plan)
    if before is not None:
        before(plan)
    commands.final_check(plan)
    write(os.path.join(out_dir, label + ".command.txt"),
          commands.format_command(plan._replace(argv=argv)))
    write(os.path.join(out_dir, label + ".prompt.md"), stdin)
    events_path = os.path.join(out_dir, label + ".events.jsonl")
    stderr_path = os.path.join(out_dir, label + ".stderr.log")
    with open(events_path, "w") as events, open(stderr_path, "w") as err:
        done = subprocess.run(argv, cwd=plan.cwd, env=plan.env, input=stdin,
                              stdout=events, stderr=err, universal_newlines=True,
                              timeout=900)
    with open(os.path.join(out_dir, label + ".exit.txt"), "w") as handle:
        handle.write("exit=%d\n" % done.returncode)
    parsed = []
    with open(events_path) as handle:
        for line in handle:
            try:
                parsed.append(json.loads(line))
            except ValueError:
                pass
    with open(stderr_path) as handle:
        stderr = handle.read()
    return done.returncode, parsed, stderr


def claude_result(events):
    results = [e for e in events if e.get("type") == "result"]
    return results[-1] if results else None


def claude_tool_results(events):
    found = []
    for event in events:
        if event.get("type") != "user":
            continue
        for item in event.get("message", {}).get("content", []) or []:
            if isinstance(item, dict) and item.get("type") == "tool_result":
                content = item.get("content")
                if isinstance(content, list):
                    content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
                found.append(str(content))
    return found


def codex_commands(events):
    found = []
    for event in events:
        item = event.get("item") or {}
        if event.get("type") == "item.completed" and item.get("type") == "command_execution":
            found.append((item.get("command"), item.get("aggregated_output") or item.get("output")))
    return found
