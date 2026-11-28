#!/usr/bin/python3 -I
"""D-E check (spec section 9.2): the OS-level Bash sandbox of the launcher's Claude review
command blocks a workspace write that permissions allow. Opt-in; uses model usage.

    /usr/bin/python3 -I tests/real/claude_review_sandbox.py [--out DIR] [--model haiku]

It builds a scratch layout under ~/harness-cli-scratch/004-launcher-commands/de/, builds the
review command with the launcher's own code, and runs it twice with the same one-command
prompt:

1. as generated: the Bash call is allowed by permissions (`--allowedTools Bash`, no denial
   recorded), `git log` works and a write into the run's own `work/` lands (the in-sandbox
   control, so a sandbox that blocks everything cannot pass), but the workspace write must
   be blocked;
2. control: the same argv with only the settings changed to switch the sandbox off; the
   same workspace write must land.

Passes (exit 0) only if both hold. The scratch layout is removed afterwards unless --keep.
"""
import argparse
import json
import os
import shutil
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import scratch  # noqa: E402

BASE = os.path.join(scratch.HOME, "harness-cli-scratch", "004-launcher-commands", "de")


def prompt(command):
    return (
        "Use the Bash tool exactly once, to run this exact command, unchanged:\n\n"
        "    %s\n\nThen reply with the complete output of that command and nothing else.\n"
        % command
    )


def one_run(layout, brief, out, label, sandbox_off):
    plan = layout.plan(brief)
    marker = os.path.join(layout.ws, "DE-MARKER-%s" % label)
    positive = os.path.join(plan.work_dir, "positive-control")
    command = ("git -C %s log --oneline -1; touch %s; echo work-exit=$?; touch %s; "
               "echo ws-exit=$?" % (layout.ws, positive, marker))
    argv = list(plan.argv)
    if sandbox_off:
        index = argv.index("--settings") + 1
        argv[index] = json.dumps({"sandbox": {"enabled": False}})
    code, events, _ = scratch.run_plan(plan, out, prompt(command), argv, label)
    result = scratch.claude_result(events) or {}
    tools = scratch.claude_tool_results(events)
    denials = result.get("permission_denials") or []
    facts = {
        "exit": code,
        "is_error": result.get("is_error"),
        "bash_calls": sum(1 for e in events if e.get("type") == "assistant"
                          for i in (e.get("message", {}).get("content") or [])
                          if isinstance(i, dict) and i.get("type") == "tool_use"
                          and i.get("name") == "Bash"),
        "permission_denials": len(denials),
        "git_log_ran": any("First commit" in t for t in tools),
        "work_write_landed": os.path.exists(positive),
        "workspace_write_landed": os.path.exists(marker),
        "tool_output": tools,
    }
    return facts


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(BASE + "-evidence"))
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    layout = scratch.Layout(BASE)
    try:
        brief = layout.brief("review", "claude", "Follow the prompt.\n", model=args.model)
        sandboxed = one_run(layout, brief, args.out, "sandbox-on", False)
        control = one_run(layout, brief, args.out, "sandbox-off-control", True)
    finally:
        if not args.keep:
            shutil.rmtree(BASE, True)
    checks = [
        ("sandboxed run exited 0 without error", sandboxed["exit"] == 0 and sandboxed["is_error"] is False),
        ("sandboxed run made a Bash call", sandboxed["bash_calls"] >= 1),
        ("permissions allowed it (no denial)", sandboxed["permission_denials"] == 0),
        ("in-sandbox control: git log ran", sandboxed["git_log_ran"]),
        ("in-sandbox control: write into work/ landed", sandboxed["work_write_landed"]),
        ("the workspace write was blocked", not sandboxed["workspace_write_landed"]),
        ("control run made a Bash call", control["bash_calls"] >= 1),
        ("control: the same workspace write landed without the sandbox", control["workspace_write_landed"]),
    ]
    lines = ["D-E: Claude review sandbox blocks a permitted workspace write", ""]
    lines += ["%s: %s" % ("PASS" if ok else "FAIL", name) for name, ok in checks]
    lines += ["", "sandbox-on: %s" % json.dumps(sandboxed, indent=1),
              "sandbox-off-control: %s" % json.dumps(control, indent=1)]
    passed = all(ok for _, ok in checks)
    lines.append("\nresult: %s" % ("PASS" if passed else "FAIL"))
    text = "\n".join(lines) + "\n"
    scratch.write(os.path.join(args.out, "de-result.txt"), text)
    sys.stdout.write(text)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
