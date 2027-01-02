"""Run trusted checks on bounded task output bytes. Never execute workspace code."""
import fcntl
import hashlib
import os
import signal
import stat
import sys
import subprocess
import time

from . import fsafe, locations, runnerclock
from .errors import HarnessError
from .evidence import encode, load, optional, put, require

PROGRAMS = {"json": """
import json, sys
def unique(items):
    if len(items) != len(dict(items)):
        raise ValueError("duplicate key")
    return dict(items)
def invalid(value):
    raise ValueError(value)
json.load(sys.stdin, object_pairs_hook=unique, parse_constant=invalid)
""", "python": "import ast,sys; ast.parse(sys.stdin.buffer.read())"}

# Run the watchdog inside the isolated session. Even SIGKILL of book
# cannot remove the deadline. The test process stays in this group.
GUARD = """
import os, signal, sys, time
deadline = time.monotonic() + int(sys.argv[1])
parent = int(sys.argv[2])
if os.getppid() != parent:
    sys.exit(1)
child = os.fork()
if child:
    while True:
        if os.getppid() != parent or time.monotonic() >= deadline:
            os.killpg(os.getpgrp(), signal.SIGKILL)
        pid, status = os.waitpid(child, os.WNOHANG)
        if pid:
            sys.exit(os.waitstatus_to_exitcode(status))
        time.sleep(.02)
del sys.argv[1:]
"""


def suite(name):
    """No setting, environment variable or job path can redirect this lookup."""
    require(locations.SLUG.fullmatch(name), "invalid suite id")
    fd = os.open("/", fsafe.DIR_FLAGS)
    try:
        parts = ["etc", "workhorse", "suites"]
        if sys.platform == "darwin":
            parts.insert(0, "private")
        for part in parts:
            child = os.open(part, fsafe.DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            st = os.fstat(fd)
            require(st.st_uid == 0 and not st.st_mode & 0o022, "unsafe suite directory")
        handle = os.open(name + ".py", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle, "rb") as stream:
            st = os.fstat(stream.fileno())
            require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0
                    and not st.st_mode & 0o022, "unsafe installed suite")
            raw = stream.read(65537)
            require(0 < len(raw) <= 65536 and b"\0" not in raw and raw.strip(), "invalid suite source")
            return raw.decode("utf8")
    finally:
        os.close(fd)


class Outstanding(HarnessError):
    pass


def failed_review(audit, folder, brief):
    rows = load(audit.source(folder + "verification.json").read_bytes())
    for spec in brief["schedule"]:
        if spec["required"] and "review" in spec["phases"]:
            row = next((r for r in reversed(rows) if r["phase"] == "review" and
                        r["identity"] == brief["identity"] and r["check"] == spec), None)
            if row and row["outcome"] in ("failed", "blocked", "timeout", "lock-timeout"):
                return True
    return False


def validate(schedule):
    require(isinstance(schedule, list), "invalid verification schedule")
    seen = set()
    for row in schedule:
        require(isinstance(row, dict) and set(row) - {"lock", "wait"} ==
                {"id", "kind", "seconds", "required", "file", "phases"}
                and all(isinstance(row.get(k), str) and locations.SLUG.fullmatch(row[k])
                        for k in ("id", "file", "lock") if k != "lock" or k in row)
                and row["id"] not in seen and type(row["required"]) is bool
                and (row["kind"] == "suite" or row["kind"] in PROGRAMS) and isinstance(row["phases"], list)
                and row["phases"] and all(p in ("review", "finish") for p in row["phases"])
                and all(type(n) is int and 1 <= n <= 3600 for n in
                        (row["seconds"], row.get("wait", 30))), "invalid verification check")
        seen.add(row["id"])
    return schedule


def resource(name):
    parent = os.open("/tmp", os.O_RDONLY | os.O_DIRECTORY)
    try:
        key = "workhorse-%d-" % os.getuid() + hashlib.sha256(name.encode()).hexdigest()
        try:
            return fsafe.make_directory(parent, key)
        except FileExistsError:
            fd = os.open(key, fsafe.DIR_FLAGS, dir_fd=parent)
            st = os.fstat(fd)
            if st.st_uid != os.getuid() or st.st_mode & 0o077:
                os.close(fd)
                raise HarnessError("unsafe verification lock")
            return fd
    finally:
        os.close(parent)


def elapsed(start):
    end = runnerclock.sample()
    return end[1] - start[1] if start and end and end[1] >= start[1] else None


def cancel(signum, frame):
    raise KeyboardInterrupt


def execute(spec, data, program=None):
    result = dict(outcome="blocked", wait_ms=None, execution_ms=None)
    lock = None
    previous = signal.signal(signal.SIGTERM, cancel)
    try:
        if program is None:
            program = PROGRAMS[spec["kind"]]
        if "lock" in spec:
            lock = resource(spec["lock"])
            start = runnerclock.sample()
            deadline = time.monotonic() + spec.get("wait", 30)
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        return dict(result, outcome="lock-timeout", wait_ms=elapsed(start))
                    time.sleep(.025)
            result["wait_ms"] = elapsed(start)
        start = runnerclock.sample()
        proc = subprocess.Popen(["/usr/bin/python3", "-ISB", "-c", GUARD + "\n" + program,
                                 str(spec["seconds"]), str(os.getpid())],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, cwd="/", env={}, start_new_session=True,
                                pass_fds=() if lock is None else (lock,))
        try:
            proc.communicate(data, timeout=spec["seconds"])
            result.update(exit=proc.returncode, outcome="passed" if not proc.returncode else "failed")
        except subprocess.TimeoutExpired:
            result.update(outcome="timeout")
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if proc.returncode is None:
                proc.wait()
                proc.stdin.close()
            result["execution_ms"] = elapsed(start)
    except KeyboardInterrupt:
        result.update(outcome="interrupted")
    except (OSError, HarnessError) as error:
        result.update(reason=str(error))
    finally:
        signal.signal(signal.SIGTERM, previous)
        if lock is not None:
            os.close(lock)
    return result


def verify(audit, fd, folder, brief, phase):
    path = folder + "verification.json"
    old = optional(audit.source(path))
    history = load(old) if old else []
    require(isinstance(history, list), "invalid verification history")
    for row in history:
        require(isinstance(row, dict) and row.get("phase") in ("review", "finish")
                and row.get("outcome") in ("passed", "failed", "blocked", "timeout",
                    "lock-timeout", "unrun", "interrupted")
                and (row["outcome"] != "passed" or (type(row.get("exit")) is int
                     and row["exit"] == 0 and row.get("revision")))
                and all(row.get(k) is None or type(row[k]) is int and row[k] >= 0
                        for k in ("wait_ms", "execution_ms")), "invalid verification observation")
    pending = []
    for spec in validate(brief.get("schedule", [])):
        if phase not in spec["phases"]:
            continue
        source = audit.source("/".join(folder.split("/")[:2]) + "/output/" + spec["file"])
        program = PROGRAMS.get(spec["kind"])
        reason = "check output file access"
        try:
            data = optional(source)
            if data is not None:
                parent = fsafe.open_beneath(audit.root, list(source.parts[:-1]))
                try:
                    require(fsafe.lstat_at(parent, spec["file"]).st_nlink == 1, "linked input")
                finally:
                    os.close(parent)
            if spec["kind"] == "suite" and fd is not None:
                program = suite(spec["id"])
        except (HarnessError, OSError, UnicodeError):
            reason = "check artifact access and trusted suite installation"
            data = None
        digest = hashlib.sha256(data).hexdigest() if data is not None else None
        key = dict(phase=phase, check=spec, revision=digest, identity=brief["identity"])
        prior = next((r for r in reversed(history) if r["phase"] == phase and
                      r["check"]["id"] == spec["id"]), {})
        if spec["kind"] == "suite":
            key["suite_sha256"] = (hashlib.sha256(program.encode()).hexdigest()
                                   if program else prior.get("suite_sha256"))
        if digest and prior.get("outcome") == "passed" and type(prior.get("exit")) is int and (
                prior["exit"] == 0 and all(prior.get(k) == v for k, v in key.items())):
            continue
        if (prior.get("outcome") in ("failed", "blocked", "lock-timeout", "timeout")
                and all(prior.get(k) == v for k, v in key.items())):
            if spec["required"]:
                pending.append(spec["id"])
            continue
        if fd is not None:
            if prior.get("outcome") == "unrun":
                prior.update(outcome="interrupted", reason="previous execution not observed")
            row = dict(key, outcome="unrun" if data is not None else "blocked",
                       reason="pending execution" if data is not None else reason)
            history.append(row)
            raw = encode(history).encode()
            put(fd, path, raw, old)
            old = raw
            if data is not None:
                row.pop("reason")
                row.update(execute(spec, data, program))
                raw = encode(history).encode()
                put(fd, path, raw, old)
                old = raw
                require(row["outcome"] != "interrupted", "verification interrupted")
                if row["outcome"] == "passed" and optional(source) == data:
                    continue
        if spec["required"]:
            pending.append(spec["id"])
    if pending:
        raise Outstanding("required verification outstanding: " + ", ".join(pending))
    return history
