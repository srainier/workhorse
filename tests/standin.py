"""A stand-in for `claude` or `codex`, configured per test (no model, no network).

The test writes `<base>/clis/bin/<provider>` as a /bin/sh script that runs this file with
the path of a scenario file. The launcher gives a CLI only an allow-listed environment, so
everything the stand-in does comes from that file and from what the launcher passes it:
the prompt on stdin (which names the brief) and, for Codex, `-o <file>`.

A scenario is a JSON object mapping a run name (`work`, `decision`, a reviewer) or `*` to a
list of steps, done in order. Strings may use {brief}, {output}, {cli}, {name}, {work}
(the working directory) and {o} (Codex's -o file).
"""
import json
import os
import re
import signal
import sys
import time


def main(scenario_path, argv):
    prompt = sys.stdin.read()
    match = re.search(r"Read `([^`]+\.brief\.md)`", prompt)
    brief = match.group(1) if match else ""
    stem = brief[: -len(".brief.md")] if brief else ""
    o_file = argv[argv.index("-o") + 1] if "-o" in argv else ""
    values = {
        "brief": brief, "output": stem + ".md", "cli": stem + ".cli",
        "name": os.path.basename(stem), "work": os.getcwd(), "o": o_file,
    }
    with open(scenario_path) as handle:
        scenario = json.load(handle)
    steps = scenario.get(values["name"], scenario.get("*", []))
    for step in steps:
        run_step(step, values, argv, prompt)
    return 0


def fds():
    import fcntl
    found = {}
    for name in sorted(os.listdir("/dev/fd"), key=int):
        fd = int(name)
        try:
            if sys.platform == "darwin":  # F_GETPATH
                path = fcntl.fcntl(fd, 50, b"\0" * 1024).split(b"\0", 1)[0].decode()
            else:
                path = os.readlink("/proc/self/fd/%d" % fd)
        except OSError:
            path = "?"
        found[fd] = path
    return found


def fill(value, values):
    if isinstance(value, str):
        for key, text in values.items():
            value = value.replace("{%s}" % key, text)
        return value
    if isinstance(value, list):
        return [fill(v, values) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, values) for k, v in value.items()}
    return value


def out(data):
    sys.stdout.write(data)
    sys.stdout.flush()


def run_step(step, values, argv, prompt):
    (action, arg), = step.items()
    arg = fill(arg, values)
    if action == "emit":
        out(json.dumps(arg) + "\n")
    elif action == "raw":
        out(arg)
    elif action == "big_line":
        out("x" * arg + "\n")
    elif action == "stderr":
        sys.stderr.write(arg)
        sys.stderr.flush()
    elif action == "sleep":
        time.sleep(arg)
    elif action == "wait_for":
        deadline = time.time() + 30
        while not os.path.exists(arg) and time.time() < deadline:
            time.sleep(0.02)
    elif action == "touch":
        with open(arg, "a"):
            pass
    elif action == "write":
        path, text = arg
        with open(path, "w") as handle:
            handle.write(text)
    elif action == "record":  # what the launcher gave the CLI, for the test to check
        with open(arg, "w") as handle:
            json.dump({"argv": argv, "cwd": os.getcwd(), "env": dict(os.environ),
                       "prompt": prompt, "pid": os.getpid(), "pgid": os.getpgrp(),
                       "fds": fds()}, handle)
    elif action == "mkdir":
        os.mkdir(arg)
    elif action == "symlink":
        target, link = arg
        if os.path.lexists(link):
            os.unlink(link)
        os.symlink(target, link)
    elif action == "hardlink":
        source, link = arg
        if os.path.lexists(link):
            os.unlink(link)
        os.link(source, link)
    elif action == "child":  # a child in the CLI's process group that outlives it
        seconds, pidfile = arg
        pid = os.fork()
        if pid == 0:
            with open(pidfile, "w") as handle:
                handle.write(str(os.getpid()))
            time.sleep(seconds)
            os._exit(0)
    elif action == "daemon":  # leaves the process group: a new session, still holding the lock
        seconds, pidfile = arg
        if os.fork() == 0:
            os.setsid()
            with open(pidfile, "w") as handle:
                handle.write(str(os.getpid()))
            os.close(1)
            time.sleep(seconds)
            os._exit(0)
    elif action == "ignore":
        for name in arg:
            signal.signal(getattr(signal, name), signal.SIG_IGN)
    elif action == "exit":
        sys.stdout.flush()
        os._exit(arg)
    elif action == "kill_self":
        os.kill(os.getpid(), getattr(signal, arg))
    elif action == "close_stdout":
        sys.stdout.flush()
        os.close(1)
    else:
        raise SystemExit("unknown step %s" % action)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
