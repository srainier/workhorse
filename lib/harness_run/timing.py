"""Sandboxed observations. Old sequence-only events remain readable."""
import fcntl
import json
import os
import re
import secrets
import time

from . import fsafe, locations, runnerclock
from .errors import HarnessError

LIMIT = 8 * 1024 * 1024
FILE = "timing.json"
EVENTS = ("launch", "complete", "interrupt", "pause", "resume", "recover", "wait", "ready")
BRIEF = re.compile(r"tasks/([^/]+)/attempts/[0-9]{2}/rounds/[0-9]{2}/"
                   r"(?:work|decision|reviews/([^/]+))[.]brief[.]md")
TOKEN = re.compile("[a-f0-9]{32}")


def register(commands):
    parser = commands.add_parser("timing", help="record runner observations or show timing")
    parser.add_argument("event", choices=EVENTS + ("show", "probe"))
    parser.add_argument("--job", required=True)
    parser.add_argument("--data-root")
    parser.add_argument("--brief")
    parser.add_argument("--source", choices=("native", "cli"))
    parser.add_argument("--run")
    parser.add_argument("--detail", action="flag")
    parser.set_defaults(handler=run)


def clock():
    boot = runnerclock.identity()
    reading = runnerclock.sample()
    if reading is None:
        return None, 0, 0, time.time_ns() // 1000000
    return boot, *reading, time.time_ns() // 1000000


def require(condition):
    if not condition:
        raise HarnessError("invalid timing evidence or transition; check timing show")


def integer(n):
    return type(n) is int and 0 <= n < 2**63


def validate(event, seq, job):
    require(isinstance(event, dict))
    kind = event.get("event")
    require(kind in EVENTS)
    extra = {"brief"} if kind == "launch" else (
        {"run"} if kind in ("complete", "interrupt") else set())
    if "version" in event:
        require(type(event["version"]) is int and event["version"] == 2)
        extra.update(("version", "awake"))
        require(integer(event.get("awake")))
        if kind == "launch":
            extra.add("run")
            if "identity" in event:
                require(event.get("source") == "native" and isinstance(event["identity"], str)
                        and TOKEN.fullmatch(event["identity"]))
                extra.add("identity")
        if kind == "complete":
            extra.add("bounds")
            bounds = event.get("bounds")
            require(bounds is None or (isinstance(bounds, list) and len(bounds) == 4
                                       and all(integer(n) for n in bounds)))
        if "run" in extra:
            require(isinstance(event.get("run"), str) and TOKEN.fullmatch(event["run"]))
    elif "run" in extra:
        require(integer(event.get("run")))
    require(set(event) == {"seq", "job", "event", "boot", "tick", "wall", "source"} | extra)
    require(event["seq"] == seq and event["job"] == job)
    for key in ("seq", "tick", "wall"):
        require(integer(event[key]))
    boot = event["boot"]
    require(boot is None or (isinstance(boot, str) and runnerclock.BOOT.fullmatch(boot)))
    if kind == "launch":
        require(event["source"] in ("cli", "native") and isinstance(event["brief"], str))
        match = BRIEF.fullmatch(event["brief"])
        require(match and locations.TASK_ID.fullmatch(match[1])
                and (not match[2] or locations.SLUG.fullmatch(match[2])))
    else:
        require(event["source"] == "runner")


def process_bounds(job, launch):
    """Read only the corresponding status via bounded, no-follow job sources."""
    path = launch["brief"][:-len(".brief.md")] + ".cli/status.json"
    try:
        data = job.job_source(*path.split("/")).read_bytes()
        status = json.loads(data.decode(), object_pairs_hook=unique_fields)
        if not isinstance(status, dict) or status.get("state") not in ("succeeded", "failed"):
            return None
        start, end = status["runner_spawn"], status["runner_exit"]
        if all(isinstance(pair, list) and len(pair) == 2 and all(map(integer, pair))
               for pair in (start, end)):
            return start + end
    except (HarnessError, KeyError, ValueError, RecursionError):
        pass
    return None


def coverage(launch, end):
    first, last = launch["tick"], end["tick"]
    if launch["source"] == "native":
        if last - first <= 60000:
            return first, last
    elif end.get("bounds"):
        start, awake, finish, stop = end["bounds"]
        if (first <= start <= finish <= last and launch["awake"] <= awake <= stop <= end["awake"]
                and abs((finish - start) - (stop - awake)) <= 100):
            return start, finish
    return None


def replay(events, job):
    require(isinstance(events, list))
    active, seen, briefs = {}, set(), set()
    offsets = [0]
    mode = start = None
    labels = ["unknown"] * len(events)
    durations, spans = [], []
    boundary = suspend = aggregate = dispatch = 0
    for i, event in enumerate(events):
        validate(event, i + 1, job)
        kind = event["event"]
        if i:
            prev = events[i - 1]
            elapsed = event["tick"] - prev["tick"]
            awake = event.get("awake", 0) - prev.get("awake", 0)
            if (not event["boot"] or event["boot"] != prev["boot"] or elapsed < 0
                    or awake < 0 or event.get("version") != prev.get("version")):
                elapsed = None
                boundary = i
            elif "awake" in event and abs(elapsed - awake) > 100:
                suspend = i
            durations.append(elapsed)
            offsets.append(offsets[-1] + (elapsed or 0))
        if kind in ("resume", "recover"):
            if kind == "resume" and mode == "pause" and start >= boundary:
                labels[start:i] = ["paused"] * (i - start)
            mode = None
            active.clear()
            briefs.clear()
        elif kind in ("wait", "pause"):
            require(not mode and not active)
            mode, start = kind, i
        elif kind == "ready":
            require(mode == "wait")
            if start >= boundary:
                labels[start:i] = ["waiting"] * (i - start)
            mode = None
        elif kind == "launch":
            token = event.get("run", i + 1)
            require(not mode and token not in seen and event["brief"] not in briefs)
            briefs.add(event["brief"])
            seen.add(token)
            active[token] = i
        else:
            run = event["run"]
            require(run in active)
            j = active.pop(run)
            briefs.remove(events[j]["brief"])
            if kind == "complete" and j >= boundary:
                dispatch += event["tick"] - events[j]["tick"]
                span = coverage(events[j], event) if j >= suspend else None
                if span:
                    aggregate += span[1] - span[0]
                    origin = offsets[j] - events[j]["tick"]
                    spans.append((origin + span[0], origin + span[1]))

    # Split adjacent observations at process boundaries. Merge overlapping
    # coverage once per interval, retaining all unobserved tails as unknown.
    totals = dict(active=0, waiting=0, paused=0, unknown=0)
    intervals = []
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        elif a < b:
            merged.append([a, b])

    def add(i, label, length):
        intervals.append([i + 1, i + 2, label, length])
        if length is not None:
            totals[label] += length

    k = 0
    for i, ms in enumerate(durations):
        if not ms:
            add(i, labels[i], ms)
            continue
        cursor, end = offsets[i:i + 2]
        while k < len(merged) and merged[k][0] < end:
            a, b = merged[k]
            if cursor < a:
                add(i, "unknown", a - cursor)
            add(i, "active", min(b, end) - max(cursor, a))
            cursor = min(b, end)
            if b > end:
                break
            k += 1
        if cursor < end:
            add(i, labels[i], end - cursor)
    return dict(intervals=intervals, totals_ms=totals, unmeasured=durations.count(None),
                aggregate_ms=aggregate, dispatch_ms=dispatch, outstanding=list(active),
                mode=mode, observations=len(events))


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
    key = job.project + "/" + job.job_id
    report = replay(events, key)
    if args.event != "launch":
        require(args.brief is None and args.source is None)
    if args.event not in ("complete", "interrupt"):
        require(args.run is None)
    if args.event == "show":
        if args.detail:
            report["events"] = events
        else:
            del report["intervals"]
        return report
    launch = None
    if args.run is not None:
        for old in events:
            if old.get("run") == args.run:
                if old["event"] == args.event:
                    return old
                if old["event"] == "launch":
                    launch = old
        require(launch is not None)
    boot, tick, awake, wall = clock()
    event = dict(event=args.event, seq=len(events) + 1, job=key, boot=boot, awake=awake,
                 tick=tick, wall=wall, source=args.source or "runner", version=2)
    if args.event == "launch":
        event.update(brief=args.brief, run=secrets.token_hex(16))
        validate(event, event["seq"], key)
        if args.source == "native":
            from .files import MissingFile
            try:
                brief = job.job_source(*args.brief.split("/")).read_frontmatter()
            except MissingFile:
                brief = {}
            if "identity" in brief:
                from .project import dispatch
                dispatch(job, brief)
                require(brief.get("launch") == "native" and brief.get("job") == job.job_id)
                event["identity"] = brief["identity"]
    elif args.run is not None:
        event["run"] = args.run
        if args.event == "complete":
            event["bounds"] = process_bounds(job, launch) if launch["source"] == "cli" else None
    events.append(event)
    replay(events, key)
    encoded = (json.dumps(events, separators=(",", ":")) + "\n").encode()
    require(len(encoded) <= LIMIT)
    fsafe.replace_atomically(fd, FILE, encoded)
    os.fsync(fd)
    return event


def lock(fd):
    deadline = time.monotonic() + 2
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.02)


def run(args, out):
    root = locations.data_root(args.data_root)
    job = locations.locate_job(root, args.job)
    if args.event == "probe":
        result = {"available": clock()[0] is not None}
    else:
        try:
            fd = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id])
            try:
                lock(fd)
                result = observe(fd, args, job)
            finally:
                os.close(fd)
        except OSError as error:
            raise HarnessError("timing unavailable: " + error.strerror)
    if result.get("boot", True) is None or result.get("available") is False:
        result["warning"] = "no comparable runner clock; durations unknown"
    print(json.dumps(result), file=out)
    return 0
