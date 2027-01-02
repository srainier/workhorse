"""Only parse bounded task output bytes. Never execute workspace code."""
import fcntl
import hashlib
import os
import signal
import subprocess
import time

from . import fsafe, locations, runnerclock
from .errors import HarnessError
from .evidence import encode, load, optional, put, require

PROGRAMS = {"json": "import json,sys; json.load(sys.stdin)",
            "python": "import ast,sys; ast.parse(sys.stdin.buffer.read())"}


def validate(schedule):
    require(isinstance(schedule, list), "invalid verification schedule")
    seen = set()
    for row in schedule:
        require(isinstance(row, dict) and set(row) - {"lock", "wait"} ==
                {"id", "kind", "seconds", "required", "file", "phases"}
                and all(isinstance(row.get(k), str) and locations.SLUG.fullmatch(row[k])
                        for k in ("id", "file", "lock") if k != "lock" or k in row)
                and row["id"] not in seen and type(row["required"]) is bool
                and row["kind"] in PROGRAMS and isinstance(row["phases"], list)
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


def execute(spec, data):
    result = dict(outcome="blocked", wait_ms=None, execution_ms=None)
    lock = None
    try:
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
        proc = subprocess.Popen(["/usr/bin/python3", "-ISB", "-c", PROGRAMS[spec["kind"]]],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, cwd="/", env={}, start_new_session=True,
                                pass_fds=() if lock is None else (lock,))
        try:
            proc.communicate(data, timeout=spec["seconds"])
            result.update(exit=proc.returncode, outcome="passed" if not proc.returncode else "failed")
        except subprocess.TimeoutExpired:
            result.update(outcome="timeout")
        finally:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                proc.stdin.close()
            result["execution_ms"] = elapsed(start)
    except KeyboardInterrupt:
        result.update(outcome="interrupted")
    except (OSError, HarnessError) as error:
        result.update(reason=str(error))
    finally:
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
        try:
            data = optional(source)
        except HarnessError:
            data = None
        digest = hashlib.sha256(data).hexdigest() if data is not None else None
        key = dict(phase=phase, check=spec, revision=digest, identity=brief["identity"])
        prior = next((r for r in reversed(history) if r["phase"] == phase and
                      r["check"]["id"] == spec["id"]), {})
        if digest and prior.get("outcome") == "passed" and type(prior.get("exit")) is int and (
                prior["exit"] == 0 and all(prior.get(k) == v for k, v in key.items())):
            continue
        if fd is not None:
            if prior.get("outcome") == "unrun":
                prior.update(outcome="interrupted", reason="previous execution not observed")
            row = dict(key, outcome="unrun" if data is not None else "blocked",
                       reason="pending execution" if data is not None else "check output file access")
            history.append(row)
            raw = encode(history).encode()
            put(fd, path, raw, old)
            old = raw
            if data is not None:
                row.pop("reason")
                row.update(execute(spec, data))
                raw = encode(history).encode()
                put(fd, path, raw, old)
                old = raw
                require(row["outcome"] != "interrupted", "verification interrupted")
                if row["outcome"] == "passed" and optional(source) == data:
                    continue
        if spec["required"]:
            pending.append(spec["id"])
    require(not pending, "required verification outstanding: " + ", ".join(pending))
