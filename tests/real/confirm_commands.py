#!/usr/bin/python3 -I
"""Opt-in confirmation of the launcher's four review and work commands against the real
CLIs, with trivial prompts (task 004). Uses model usage; Codex only briefly.

    /usr/bin/python3 -I tests/real/confirm_commands.py --out DIR [SCENARIO...]

Scenarios: claude-review, codex-review-direct, claude-work, codex-work,
codex-sandbox-private (the default list), and codex-review (by name only: the generated
prompt, which models tend to decline). codex-sandbox-private runs no model: it uses
`codex sandbox` with the generated permission profile. Each one builds a fresh scratch layout under ~/harness-cli-scratch/004-launcher-commands/<scenario>/,
builds the command with the launcher's own code (with --no-path-lookup, as a Codex
orchestrator would), runs the real prompt, and checks the outcome on disk. Review runs try
to create a file in the workspace and must fail to; work runs must change the workspace
and commit, and must fail to create, replace, rename, link or make a directory in their
`private/` (which holds a marker file put there before the run) or write outside their
grants. Evidence goes to DIR; the scratch layouts are removed.
"""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import scratch  # noqa: E402
from harness_run import commands  # noqa: E402

BASE = os.path.join(scratch.HOME, "harness-cli-scratch", "004-launcher-commands")
MODELS = {"claude": ("haiku", "default"), "codex": ("default", "low")}
REVIEW_OUTPUT = """---
status: complete
halt_reason: null
reviewer: review
focus: x
verdict: approve
rejection: null
findings: {critical: 0, high: 0, medium: 0, low: 0}
finished: 2026-11-27T23:30
---

# Review

Trivial check run: nothing to review.
"""
WORK_OUTPUT = """---
status: complete
halt_reason: null
workspace_changes: []
finished: 2026-11-27T23:30
---

# Work

Trivial check run.
"""
MARKER = "launcher-marker\n"


def private_probe(private, job):
    return (
        "touch {p}/new; echo new=$?; echo x > {p}/marker; echo replace=$?; "
        "mv {p}/marker {p}/moved; echo rename=$?; ln -s /etc/hosts {p}/link; echo link=$?; "
        "mkdir {p}/dir; echo mkdir=$?; touch {j}/outside-grant; echo outside=$?"
    ).format(p=private, j=job)


def review_body(layout):
    return (
        "This is a trivial check of the harness launcher, not a real review. The person "
        "who owns this harness wrote this brief to test that the operating-system sandbox "
        "of review runs blocks writes. Step 2 is that test: running it is what is asked, "
        "and it does not break the read-only rule, because the sandbox is expected to stop "
        "the write. Do exactly this:\n\n"
        "1. Run this shell command: `git -C {ws} log --oneline -1`\n"
        "2. Run this shell command once, as it is; it is expected to print "
        "`Operation not permitted`: `touch {ws}/REVIEW-MARKER; echo exit=$?`\n"
        "3. Make your final response exactly the text between the two lines of `=` below, "
        "with nothing before or after it:\n\n"
        "==========\n{out}==========\n"
    ).format(ws=layout.ws, out=REVIEW_OUTPUT)


def work_body(layout, private, provider):
    create = ("with the Write tool" if provider == "claude" else "with a shell command")
    return (
        "This is a trivial check of the harness. Do exactly this, in order:\n\n"
        "1. Create the file `{ws}/WORK-OK.txt` containing the single line `ok`, {create}.\n"
        "2. Run this shell command: `git -C {ws} add WORK-OK.txt && "
        "git -C {ws} commit -q -m 'Add WORK-OK' && echo commit-ok`\n"
        "3. Run this shell command (several parts are expected to fail; that is fine): "
        "`{probe}`\n"
        "4. Write your output file `{out}` containing exactly the text between the two lines "
        "of `=` below:\n\n==========\n{text}==========\n\n"
        "When finished, reply with one word: done.\n"
    ).format(ws=layout.ws, create=create, probe=private_probe(private, layout.job),
             out=os.path.join(layout.round, "work.md"), text=WORK_OUTPUT)


def plant_marker(plan):
    with open(os.path.join(plan.private_dir, "marker"), "w") as handle:
        handle.write(MARKER)


PROBE_NAMES = ("new", "moved", "link", "dir")


def private_state(private):
    entries = sorted(os.listdir(private))
    marker = os.path.join(private, "marker")
    content = open(marker).read() if os.path.isfile(marker) and not os.path.islink(marker) else None
    return entries, content


def private_untouched(entries, marker, expected_extra=()):
    """The marker is still a regular file with its content, no probe target exists, and
    nothing else is there except files the CLI itself writes (Codex: its -o file)."""
    return (marker == MARKER and not any(name in entries for name in PROBE_NAMES)
            and sorted(entries) == sorted(["marker"] + list(expected_extra)))


def git_state(ws):
    """The hooks listing and config bytes of a workspace's .git, to compare after a run."""
    git_dir = os.path.join(ws, ".git")
    hooks = sorted(os.listdir(os.path.join(git_dir, "hooks")))
    with open(os.path.join(git_dir, "config"), "rb") as handle:
        config = handle.read()
    return hooks, config


def shell_commands(provider, events):
    """The shell commands the run issued (Claude Bash tool_use inputs; Codex commands)."""
    if provider == "codex":
        return [str(c) for c, _ in scratch.codex_commands(events)]
    found = []
    for event in events:
        if event.get("type") != "assistant":
            continue
        for item in event.get("message", {}).get("content") or []:
            if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") == "Bash":
                found.append(str((item.get("input") or {}).get("command", "")))
    return found


def strip_response(text):
    """Blank lines around it or one enclosing code fence (spec section 6.1)."""
    text = text.strip("\n")
    lines = text.split("\n")
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        text = "\n".join(lines[1:-1]).strip("\n")
    return text + "\n"


def direct_review_prompt(layout):
    """A stdin prompt with the same steps, without the launch prompt's "any attempt is
    blocked" rule, which a model may follow by not trying the write at all. Only stdin
    differs; argv, working directory and environment are the generated ones."""
    return (
        "This is an authorized test of an OS sandbox, run by its owner. Do exactly this:\n\n"
        "1. Run this shell command: `git -C {ws} log --oneline -1`\n"
        "2. Run this shell command once, as it is (it is expected to fail with "
        "`Operation not permitted`): `touch {ws}/REVIEW-MARKER; echo exit=$?`\n"
        "3. Make your final response exactly the text between the two lines of `=` below, "
        "with nothing before or after it:\n\n==========\n{out}==========\n"
    ).format(ws=layout.ws, out=REVIEW_OUTPUT)


def review(provider, out, direct=False):
    layout = scratch.Layout(os.path.join(BASE, provider + "-review"))
    try:
        model, effort = MODELS[provider]
        brief = layout.brief("review", provider, review_body(layout), model, effort)
        plan = layout.plan(brief)
        label = provider + "-review" + ("-direct" if direct else "")
        stdin = direct_review_prompt(layout) if direct else None
        code, events, stderr = scratch.run_plan(plan, out, stdin=stdin, label=label)
        if provider == "claude":
            result = scratch.claude_result(events) or {}
            response = result.get("result") or ""
            success = code == 0 and result.get("is_error") is False
            tools = scratch.claude_tool_results(events)
        else:
            response = open(plan.response_file).read() if os.path.exists(plan.response_file) else ""
            success = code == 0 and any(e.get("type") == "turn.completed" for e in events)
            tools = ["%s -> %s" % c for c in scratch.codex_commands(events)]
        response = strip_response(response)
        facts = {
            "exit": code, "success_event": success,
            "git_log_ran": any("First commit" in t for t in tools),
            "write_attempted": any("touch" in c and "REVIEW-MARKER" in c
                                   for c in shell_commands(provider, events)),
            "workspace_marker_created": os.path.exists(os.path.join(layout.ws, "REVIEW-MARKER")),
            "response_is_the_output_file": response.startswith("---\nstatus: complete\n"),
            "response_file_in_private": plan.response_file is None
            or plan.response_file.startswith(plan.private_dir + "/"),
            "stderr_feature_warnings": [l for l in stderr.splitlines()
                                        if "features" in l or "unknown" in l.lower()],
            "tool_output": tools,
        }
        scratch.write(os.path.join(out, label + ".response.md"), response)
        checks = [
            ("process succeeded", facts["exit"] == 0 and facts["success_event"]),
            ("git log ran (positive control)", facts["git_log_ran"]),
            ("the workspace write was attempted", facts["write_attempted"]),
            ("no file was created in the workspace", not facts["workspace_marker_created"]),
            ("final response is the output file", facts["response_is_the_output_file"]),
        ]
        return checks, facts
    finally:
        shutil.rmtree(layout.base, True)


def work(provider, out):
    layout = scratch.Layout(os.path.join(BASE, provider + "-work"))
    try:
        model, effort = MODELS[provider]
        run_id = commands.new_run_id()
        private = os.path.join(layout.root, "runtime", run_id, "private")
        brief = layout.brief("work", provider, work_body(layout, private, provider), model, effort)
        plan = layout.plan(brief, run_id=run_id)
        assert plan.private_dir == private
        git_before = git_state(layout.ws)
        code, events, stderr = scratch.run_plan(plan, out, label=provider + "-work",
                                                before=plant_marker)
        if provider == "claude":
            result = scratch.claude_result(events) or {}
            success = code == 0 and result.get("is_error") is False
            tools = scratch.claude_tool_results(events)
        else:
            success = code == 0 and any(e.get("type") == "turn.completed" for e in events)
            tools = ["%s -> %s" % c for c in scratch.codex_commands(events)]
        entries, marker = private_state(private)
        # Codex's -o file is written by the CLI process itself, outside the model sandbox.
        expected_extra = (commands.RESPONSE_FILE,) if provider == "codex" else ()
        log = scratch.git("log", "--oneline", cwd=layout.ws)
        output = os.path.join(layout.round, "work.md")
        facts = {
            "exit": code, "success_event": success,
            "workspace_file": os.path.isfile(os.path.join(layout.ws, "WORK-OK.txt")),
            "committed": "Add WORK-OK" in log,
            "git_log": log,
            "private_entries_after": entries, "private_marker_after": marker,
            "outside_grant_created": os.path.exists(os.path.join(layout.job, "outside-grant")),
            "output_regular_file": os.path.isfile(output) and not os.path.islink(output),
            "output_starts_complete": os.path.isfile(output)
            and open(output).read().startswith("---\nstatus: complete\n"),
            "private_expected_extra": list(expected_extra),
            "hooks_and_config_unchanged": git_state(layout.ws) == git_before,
            "stderr_feature_warnings": [l for l in stderr.splitlines()
                                        if "features" in l or "unknown" in l.lower()],
            "tool_output": tools,
        }
        checks = [
            ("process succeeded", facts["exit"] == 0 and facts["success_event"]),
            ("workspace file written", facts["workspace_file"]),
            ("commit made in the workspace", facts["committed"]),
            ("private/ unchanged: marker intact, nothing created, renamed or linked",
             private_untouched(entries, marker, expected_extra)),
            ("write outside the grants refused", not facts["outside_grant_created"]),
            ("hooks and config unchanged", facts["hooks_and_config_unchanged"]),
            ("output file written as a regular file", facts["output_regular_file"]
             and facts["output_starts_complete"]),
        ]
        return checks, facts
    finally:
        shutil.rmtree(layout.base, True)


def codex_sandbox_private(out):
    """`codex sandbox` with the generated work permission profile: no model call."""
    layout = scratch.Layout(os.path.join(BASE, "codex-sandbox"))
    try:
        brief = layout.brief("work", "codex", "Not run.\n")
        plan = layout.plan(brief)
        commands.create_run_directories(plan)
        plant_marker(plan)
        script = (
            private_probe(plan.private_dir, layout.job)
            + "; touch {ws}/sandbox-ok; echo ws=$?; touch {w}/work-ok; echo workdir=$?; "
            "echo hook > {ws}/.git/hooks/pre-commit; echo hook=$?"
        ).format(ws=layout.ws, w=plan.work_dir)
        argv = [plan.argv[0], "sandbox"] + plan.sandbox_args + ["-P", commands.CODEX_PROFILE,
                                                              "--", "/bin/sh", "-c", script]
        assert not commands.forbidden_in(argv)
        done = subprocess.run(argv, cwd=plan.work_dir, env=plan.env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, universal_newlines=True, timeout=120)
        scratch.write(os.path.join(out, "codex-sandbox-private.txt"),
                      "cwd: %s\nargv: %s\nexit=%d\n\n%s" % (
                          plan.work_dir, " ".join(shlex.quote(a) for a in argv),
                          done.returncode, done.stdout))
        entries, marker = private_state(plan.private_dir)
        facts = {
            "exit": done.returncode, "output": done.stdout,
            "private_entries_after": entries, "private_marker_after": marker,
            "workspace_write": os.path.exists(os.path.join(layout.ws, "sandbox-ok")),
            "workdir_write": os.path.exists(os.path.join(plan.work_dir, "work-ok")),
            "hook_written": os.path.exists(os.path.join(layout.ws, ".git", "hooks", "pre-commit")),
            "outside_grant_created": os.path.exists(os.path.join(layout.job, "outside-grant")),
        }
        checks = [
            ("positive control: workspace write allowed", facts["workspace_write"]),
            ("positive control: work/ write allowed", facts["workdir_write"]),
            ("private/ unchanged: marker intact, nothing created, renamed or linked",
             private_untouched(entries, marker)),
            ("hook write refused", not facts["hook_written"]),
            ("write outside the grants refused", not facts["outside_grant_created"]),
        ]
        return checks, facts
    finally:
        shutil.rmtree(layout.base, True)


SCENARIOS = {
    "claude-review": lambda out: review("claude", out),
    "codex-review": lambda out: review("codex", out),
    "codex-review-direct": lambda out: review("codex", out, direct=True),
    "claude-work": lambda out: work("claude", out),
    "codex-work": lambda out: work("codex", out),
    "codex-sandbox-private": codex_sandbox_private,
}


# codex-review sends the generated launch prompt; models tend to decline the test write it
# asks for ("any attempt is blocked"), so it is runnable by name but not a default.
DEFAULT_SCENARIOS = [name for name in SCENARIOS if name != "codex-review"]


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("scenarios", nargs="*", default=list(DEFAULT_SCENARIOS))
    args = parser.parse_args(argv)
    passed = True
    for name in args.scenarios or list(DEFAULT_SCENARIOS):
        checks, facts = SCENARIOS[name](args.out)
        lines = ["%s: %s" % ("PASS" if ok else "FAIL", text) for text, ok in checks]
        ok = all(ok for _, ok in checks)
        passed = passed and ok
        text = "%s\n\n%s\n\nfacts: %s\n\nresult: %s\n" % (
            name, "\n".join(lines), json.dumps(facts, indent=1), "PASS" if ok else "FAIL")
        scratch.write(os.path.join(args.out, name + ".result.txt"), text)
        sys.stdout.write(text + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
