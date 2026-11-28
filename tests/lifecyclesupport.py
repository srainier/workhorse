"""Fixtures for the lifecycle tests: stand-in CLIs (tests/standin.py), event builders and
helpers to run `start`, `run`, `status` and `wait` as the orchestrator does."""
import json
import os
import signal
import subprocess
import sys
import time

import launchsupport as L

LAUNCHER = os.path.join(L.REPO, "bin", "harness-run")
STANDIN = os.path.join(L.REPO, "tests", "standin.py")

WORK_OK = "---\nstatus: complete\nhalt_reason: null\nworkspace_changes: []\n---\n\n# Work\n"
WORK_HALT = ("---\nstatus: halt\nhalt_reason: needs-human\nworkspace_changes: []\n---\n\n"
             "# Work\n\nQuestions.\n")
REVIEW_OK = ("---\nstatus: complete\nhalt_reason: null\nreviewer: review\nverdict: approve\n"
             "findings: {critical: 0, high: 0, medium: 0, low: 0}\n---\n\n# Review\n")
DECISION_OK = "---\nstatus: complete\ndecision: proceed\nhalt_reason: null\n---\n\n# Decision\n"


# -- events -------------------------------------------------------------------------------

def c_init():
    return {"emit": {"type": "system", "subtype": "init", "model": "stand-in", "tools": []}}


def c_tool(name, **arguments):
    return {"emit": {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": name, "input": arguments}]}}}


def c_text(text):
    return {"emit": {"type": "assistant", "message": {"content": [
        {"type": "text", "text": text}]}}}


def c_error(code, text):
    return {"emit": {"type": "assistant", "error": code, "message": {"content": [
        {"type": "text", "text": text}]}}}


def c_result(text, is_error=False, **fields):
    event = {"type": "result", "subtype": "success", "is_error": is_error, "result": text,
             "permission_denials": []}
    event.update(fields)
    return {"emit": event}


def x_start():
    return [{"emit": {"type": "thread.started", "thread_id": "t"}},
            {"emit": {"type": "turn.started"}}]


def x_command(command):
    return {"emit": {"type": "item.started", "item": {
        "id": "i", "type": "command_execution", "command": command, "status": "in_progress"}}}


def x_message(text):
    return {"emit": {"type": "item.completed", "item": {
        "id": "m", "type": "agent_message", "text": text}}}


def x_done():
    return {"emit": {"type": "turn.completed", "usage": {}}}


def x_failed(message):
    return {"emit": {"type": "turn.failed", "error": {"message": message}}}


def x_error(message):
    return {"emit": {"type": "error", "message": message}}


def claude_success(output=WORK_OK, write=True, result=None):
    """A Claude work run (write) or a captured run (result is the output)."""
    steps = [c_init(), c_tool("Bash", command="git log", description="Show the log")]
    if write:
        steps.append({"write": ["{output}", output]})
    steps.append(c_result(output if result is None else result))
    return steps


def codex_success(output=WORK_OK, write=True):
    steps = x_start() + [x_command("/bin/zsh -lc 'git log'")]
    if write:
        steps.append({"write": ["{output}", output]})
    steps += [{"write": ["{o}", output if not write else "done"]}, x_message("done"), x_done()]
    return steps


def reports(text):
    """Parse status/wait output into a list of dicts."""
    found = []
    for block in text.strip().split("\n\n"):
        entry = {}
        for line in block.splitlines():
            key, _, value = line.partition(": ")
            entry[key] = value
        if entry:
            found.append(entry)
    return found


class LifecycleCase(L.ScratchCase):
    """A scratch data root whose `clis` are stand-ins driven by one scenario file."""

    def setUp(self):
        super().setUp()
        self.scenario_path = os.path.join(self.base, "clis", "scenario.json")
        self.signals = os.path.join(self.base, "signals")
        os.mkdir(self.signals)
        for name, path in self.clis.items():
            self.standin(path)
        self.scenario({})
        self.addCleanup(self.kill_leftovers)

    def standin(self, path):
        with open(path, "w") as handle:
            handle.write('#!/bin/sh\nexec /usr/bin/python3 -I %s %s "$@"\n'
                         % (STANDIN, self.scenario_path))
        os.chmod(path, 0o755)

    def scenario(self, mapping=None, **by_name):
        data = dict(mapping or {})
        data.update(by_name)
        with open(self.scenario_path, "w") as handle:
            json.dump(data, handle)

    def sig(self, name):
        return os.path.join(self.signals, name)

    def go(self, name):
        with open(self.sig(name), "w"):
            pass

    # -- paths ----------------------------------------------------------------------------

    def round_dir(self):
        return os.path.join(self.task_dir, L.ROUND)

    def paths(self, kind="work", reviewer="review"):
        if kind == "work":
            stem = os.path.join(self.round_dir(), "work")
        elif kind == "decide":
            stem = os.path.join(self.round_dir(), "decision")
        else:
            stem = os.path.join(self.round_dir(), "reviews", reviewer)
        return {"brief": stem + ".brief.md", "output": stem + ".md", "cli": stem + ".cli"}

    def status_json(self, kind="work", reviewer="review"):
        with open(os.path.join(self.paths(kind, reviewer)["cli"], "status.json")) as handle:
            return json.load(handle)

    # -- the launcher ---------------------------------------------------------------------

    def launcher(self, *args, timeout=60):
        return subprocess.run(
            [LAUNCHER] + list(args), env={"PATH": "/usr/bin:/bin"}, cwd=self.base,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
            timeout=timeout,
        )

    def start(self, *briefs):
        return self.launcher("start", "--data-root", self.root, "--no-path-lookup", *briefs)

    def run_fg(self, brief):
        return self.launcher("run", "--data-root", self.root, "--no-path-lookup", brief)

    def status(self, *briefs):
        done = self.launcher("status", *briefs)
        return done.returncode, reports(done.stdout), done

    def wait(self, *briefs, timeout=20):
        done = self.launcher("wait", *briefs, "--timeout", str(timeout), timeout=timeout + 30)
        return done.returncode, reports(done.stdout), done

    def until(self, condition, timeout=20, message="condition"):
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = condition()
            if value:
                return value
            time.sleep(0.05)
        self.fail("timed out waiting for %s" % message)

    def finished(self, *briefs, timeout=30):
        code, found, done = self.wait(*briefs, timeout=timeout)
        self.assertNotEqual(code, 2, done.stdout)
        return code, found

    # -- cleanup --------------------------------------------------------------------------

    def kill_leftovers(self):
        pids = set()
        for directory, _dirs, files in os.walk(self.task_dir):
            if "status.json" in files:
                try:
                    with open(os.path.join(directory, "status.json")) as handle:
                        status = json.load(handle)
                except (OSError, ValueError):
                    continue
                for key in ("supervisor_pid", "cli_pid"):
                    if isinstance(status.get(key), int):
                        pids.add(status[key])
        for name in os.listdir(self.signals):
            if name.endswith(".pid"):
                try:
                    with open(os.path.join(self.signals, name)) as handle:
                        pids.add(int(handle.read().strip() or 0))
                except (OSError, ValueError):
                    pass
        for pid in pids:
            if pid > 1 and pid not in (os.getpid(), os.getpgrp()):
                for kill in (os.killpg, os.kill):
                    try:
                        kill(pid, signal.SIGKILL)
                    except OSError:
                        pass


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still answers; ask ps.
    done = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], stdout=subprocess.PIPE,
                          universal_newlines=True)
    return bool(done.stdout.strip()) and not done.stdout.strip().startswith("Z")


def snapshot(path):
    st = os.lstat(path)
    with open(path, "rb") as handle:
        return (handle.read(), st.st_ino, st.st_mtime_ns, st.st_nlink)
