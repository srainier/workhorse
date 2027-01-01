"""Orchestrator-only observations. No provider events or history inference."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from . import fsafe, locations
from .errors import HarnessError

LIMIT = 8 * 1024 * 1024
FILE = "timing.json"
EVENTS = ("launch", "complete", "interrupt", "pause", "resume", "wait", "ready")
BRIEF = re.compile(r"tasks/([^/]+)/attempts/[0-9]{2}/rounds/[0-9]{2}/"
                   r"(?:work|decision|reviews/([^/]+))[.]brief[.]md")


def register(commands):
    parser = commands.add_parser("timing", help="record runner observations or show timing")
    parser.add_argument("event", choices=EVENTS + ("show",))
    parser.add_argument("--job", required=True)
    parser.add_argument("--data-root")
    parser.add_argument("--brief")
    parser.add_argument("--source", choices=("native", "cli"))
    parser.add_argument("--run", type=int)
    parser.set_defaults(handler=run)


def clock():
    try:
        if sys.platform == "darwin":
            boot = subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], timeout=2).decode()
        else:
            boot = Path("/proc/sys/kernel/random/boot_id").read_text()
        boot = boot.strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        boot = None
    # Explicit system clock even on macOS Python 3.9, where monotonic()
    # can have a process-specific origin.
    tick = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    return boot, tick // 1000000, time.time_ns() // 1000000


def require(condition):
    if not condition:
        raise HarnessError("invalid timing evidence or transition; check timing show")


def validate(event, seq, job):
    require(isinstance(event, dict))
    kind = event.get("event")
    require(kind in EVENTS)
    extra = {"brief"} if kind == "launch" else (
        {"run"} if kind in ("complete", "interrupt") else set())
    require(set(event) == {"seq", "job", "event", "boot", "tick", "wall", "source"} | extra)
    require(event["seq"] == seq and event["job"] == job)
    for key in ("seq", "tick", "wall"):
        require(type(event[key]) is int and 0 <= event[key] < 2**63)
    boot = event["boot"]
    require(boot is None or (isinstance(boot, str) and re.fullmatch("[a-fA-F0-9-]{36}", boot)))
    if kind == "launch":
        require(event["source"] in ("cli", "native") and isinstance(event["brief"], str))
        match = BRIEF.fullmatch(event["brief"])
        require(match and locations.TASK_ID.fullmatch(match[1])
                and (not match[2] or locations.SLUG.fullmatch(match[2])))
    else:
        require(event["source"] == "runner")
        if extra:
            require(type(event["run"]) is int)


def replay(events, job):
    require(isinstance(events, list))
    active = {}
    mode = None
    start = None
    # Difference array of matched runs. Unclosed observations contribute nothing.
    delta = [0] * len(events)
    labels = ["unknown"] * len(events)
    durations = []
    boundary = 0
    for i, event in enumerate(events):
        validate(event, i + 1, job)
        kind = event["event"]
        if i:
            prev = events[i - 1]
            elapsed = event["tick"] - prev["tick"]
            if not event["boot"] or event["boot"] != prev["boot"] or elapsed < 0:
                elapsed = None
                boundary = i
            durations.append(elapsed)
        if kind == "resume":
            if mode == "pause" and start >= boundary:
                labels[start:i] = ["paused"] * (i - start)
            mode = None
            active.clear()
        elif kind in ("wait", "pause"):
            require(not mode and not active)
            mode, start = kind, i
        elif kind == "ready":
            require(mode == "wait")
            if start >= boundary:
                labels[start:i] = ["waiting"] * (i - start)
            mode = None
        elif kind == "launch":
            require(not mode and event["brief"] not in active.values())
            active[i + 1] = event["brief"]
        else:
            run = event["run"]
            require(run in active)
            del active[run]
            if kind == "complete" and run - 1 >= boundary:
                delta[run - 1] += 1
                delta[i] -= 1

    totals = dict(active=0, waiting=0, paused=0, unknown=0)
    intervals = []
    count = aggregate = 0
    for i, ms in enumerate(durations):
        count += delta[i]
        label = "active" if count else labels[i]
        intervals.append([i + 1, i + 2, label, ms])
        if ms is not None:
            totals[label] += ms
            aggregate += count * ms
    return dict(events=events, intervals=intervals, totals_ms=totals,
                aggregate_ms=aggregate, outstanding=list(active), mode=mode)


def unique_fields(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs))
    return fields


def observe(fd, args, job):
    raw, error = fsafe.read_at(fd, FILE, LIMIT)
    require(error in (None, "missing"))
    try:
        events = [] if raw is None else json.loads(
            raw.decode("utf8"), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise HarnessError("malformed timing.json")
    report = replay(events, job)
    if args.event != "launch":
        require(args.brief is None and args.source is None)
    if args.event not in ("complete", "interrupt"):
        require(args.run is None)
    if args.event == "show":
        return report
    if args.run is not None:
        for old in events:
            if old.get("run") == args.run and old["event"] == args.event:
                return old
    boot, tick, wall = clock()
    event = dict(event=args.event, seq=len(events) + 1, job=job, boot=boot,
                 tick=tick, wall=wall, source=args.source or "runner")
    if args.event == "launch":
        event["brief"] = args.brief
    elif args.run is not None:
        event["run"] = args.run
    events.append(event)
    replay(events, job)
    encoded = (json.dumps(events, indent=2) + "\n").encode()
    require(len(encoded) <= LIMIT)
    fsafe.replace_atomically(fd, FILE, encoded)
    return event


def run(args, out):
    root = locations.data_root(args.data_root)
    job = locations.locate_job(root, args.job)
    try:
        fd = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id])
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = observe(fd, args, job.project + "/" + job.job_id)
        finally:
            os.close(fd)
    except OSError as error:
        raise HarnessError("timing unavailable: " + error.strerror)
    print(json.dumps(result), file=out)
    return 0
