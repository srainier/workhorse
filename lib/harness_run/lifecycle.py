"""`start`, `run`, the supervisor, `status` and `wait` (spec sections 3.2, 8.1, 10.2, 11.1,
12; plan D7, D8).

`start` checks each brief (`launch.prepare`), creates its `<name>.cli/` fresh, takes the
run's lock, writes the command and prompt, creates the run directories, then forks a
supervisor into a new session and returns once that supervisor has started the CLI. `run`
does the same supervision in the foreground. The supervisor streams the CLI's events into
`events.jsonl`, keeps `activity` in `status.json` current, and at the end decides success
(exit 0, the CLI's success result, a valid output file) or a failure category.

Every write goes through descriptors held from the start (`fsafe`): `<name>.cli/` and the
brief's directory, which the orchestrator can change while the launcher runs. `status` and
`wait` only read.

Liveness: `lock` in `<name>.cli/` is held with `flock(LOCK_SH)` through two separate open
file descriptions, one kept by the supervisor and one given to the CLI process, so the lock
is held while either lives, and the CLI cannot release the supervisor's hold. Readers test
it with `LOCK_EX | LOCK_NB`. The supervisor writes the final `status.json` before it lets
go, so a reader that finds the lock free and then reads `status.json` sees the final state.
"""
import errno
import fcntl
import json
import os
import select
import signal
import stat
import subprocess
import threading
import time

from . import briefs, commands, events, frontmatter, fsafe, launch, outputs, runnerclock
from .anchors import UsageError
from .errors import AlreadyExists, HarnessError, LaunchRefusal, show_path
from .settings import PROVIDERS

COMMAND = "command.txt"
PROMPT = "prompt.md"
EVENTS = "events.jsonl"
STDERR = "stderr.log"
RESPONSE = "response.md"
STATUS = "status.json"
LOCK = "lock"
CAPTURE = "output.md"           # temporary name of a captured output inside `.cli/`

RUNNING, SUCCEEDED, FAILED, INTERRUPTED = "running", "succeeded", "failed", "interrupted"
NOT_STARTED, ANOMALY = "not-started", "anomaly"

STARTED, EXISTS, REFUSED, START_FAILED = "started", "exists", "refused", "failed"

MAX_STATUS_BYTES = 1024 * 1024
MAX_LOG_BYTES = 1024 * 1024 * 1024    # events.jsonl stops growing here; reading goes on
MAX_STDERR_TAIL = 64 * 1024
ACTIVITY_INTERVAL = 0.5               # seconds between activity writes
CONFIRM_TIMEOUT = 30.0                # seconds `start` waits for the supervisor
GROUP_GRACE = 2.0                     # seconds between SIGTERM and SIGKILL to the group
READER_GRACE = 5.0                    # seconds to wait for stdout to close after that

EXIT_SUCCEEDED, EXIT_FAILED, EXIT_RUNNING, EXIT_ERROR = 0, 1, 2, 3


def stem_paths(brief_path):
    """(directory, name, kind) of a brief path `<dir>/<name>.brief.md`."""
    directory, base = os.path.split(brief_path)
    if not base.endswith(".brief.md") or base == ".brief.md":
        raise UsageError("%s is not a <name>.brief.md path" % show_path(brief_path))
    name = base[: -len(".brief.md")]
    if os.path.basename(directory) == "reviews":
        kind = "review"
    elif name in briefs.KINDS_BY_NAME:
        kind = briefs.KINDS_BY_NAME[name]
    else:
        raise UsageError("%s is not a work, decision or review brief" % show_path(brief_path))
    return directory, name, kind


def _now():
    return events.now_text()


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def _json(data):
    return (json.dumps(data, indent=2, ensure_ascii=True) + "\n").encode("ascii")


# -- start and run ------------------------------------------------------------------------

class Outcome:
    def __init__(self, brief, outcome, message="", supervisor=None):
        self.brief = brief
        self.outcome = outcome
        self.message = message
        self.supervisor = supervisor

    def line(self):
        shown = show_path(self.brief)
        if self.message:
            return "%s: %s: %s" % (self.outcome, shown, events.clean(self.message, 600))
        return "%s: %s" % (self.outcome, shown)


def start_briefs(args, foreground=False, environ=None):
    """Start every brief of a `start` (or the one of a `run`). Returns a list of Outcome.
    One brief's failure never stops the others."""
    from . import anchors, locations
    temps = anchors.temp_directories(os.environ if environ is None else environ)
    try:
        data_root = anchors.check_data_root(
            args.data_root, temps, anchors.launcher_paths(locations.HARNESS_REPO),
            locations.HARNESS_REPO)
    except HarnessError as error:
        return [Outcome(b, REFUSED, "%s (not recorded: the data root is not trusted)" % error)
                for b in args.briefs]
    results = []
    for brief in args.briefs:
        try:
            results.append(_start_one(args, brief, data_root, foreground, environ))
        except Exception as error:  # report it and go on with the next brief
            results.append(Outcome(brief, START_FAILED, "internal error: %s: %s" % (
                type(error).__name__, show_path(error))))
    return results


def _start_one(args, brief, data_root, foreground, environ):
    from . import project, timing
    try:
        parts, kind, _reviewer, name = briefs._brief_parts(data_root, brief, args.data_root)
    except HarnessError as error:
        return Outcome(brief, REFUSED, "%s (not recorded)" % error)
    try:
        dir_fd = fsafe.open_beneath(data_root, parts[:-1])
    except (OSError, HarnessError) as error:
        return Outcome(brief, REFUSED, "the brief's directory cannot be opened without "
                       "following links (%s) (not recorded)" % _reason(error))
    try:
        if fsafe.lstat_at(dir_fd, name + ".cli") is not None:
            return Outcome(brief, EXISTS, "%s.cli/ already exists" % name)
        if fsafe.lstat_at(dir_fd, name + ".md") is not None:
            return Outcome(brief, EXISTS, "the output %s.md already exists" % name)
        try:
            plan = launch.prepare(args, brief, environ=environ)
        except AlreadyExists as error:
            return Outcome(brief, EXISTS, str(error))
        except LaunchRefusal as error:
            return _record_refusal(dir_fd, name, brief, error.category, str(error))
        except project.Busy as error:
            return Outcome(brief, REFUSED, str(error))
        except UsageError:
            raise
        except HarnessError as error:
            return _record_refusal(dir_fd, name, brief, events.REFUSED, str(error))
        # Serialize the last check through live reservation with book and
        # project --apply. No CLI directory exists yet if either lock is busy.
        try:
            tasks = fsafe.open_beneath(data_root, parts[:5])
            try:
                timing.lock(tasks)
                check_same_directory(dir_fd, os.path.dirname(plan.output_path))
                briefs.load_brief(data_root, brief, args.data_root)
                supervisor = _reserve(dir_fd, name, kind, brief, plan)
            finally:
                os.close(tasks)
        except BlockingIOError:
            return Outcome(brief, REFUSED, "job busy, retry the same command")
        except project.Busy as error:
            return Outcome(brief, REFUSED, str(error))
        except HarnessError as error:
            return _record_refusal(dir_fd, name, brief, events.REFUSED, str(error))
        if isinstance(supervisor, Outcome):
            return supervisor
        if foreground:
            supervisor.supervise(foreground=True)
            supervisor.close()
            return Outcome(brief, STARTED, supervisor=supervisor)
        return _detach(brief, supervisor)
    finally:
        os.close(dir_fd)


def check_same_directory(dir_fd, path):
    """The directory held since the brief was first opened is still the one at `path`,
    which `launch.prepare` checked by path: nothing was swapped in between."""
    try:
        st = os.lstat(path)
    except OSError:
        st = None
    held = os.fstat(dir_fd)
    if st is None or not stat.S_ISDIR(st.st_mode) or \
            (st.st_dev, st.st_ino) != (held.st_dev, held.st_ino):
        raise LaunchRefusal("the brief's directory %s was replaced while it was being "
                            "checked" % show_path(path))


def _reason(error):
    if isinstance(error, OSError):
        return error.strerror or str(error)
    return str(error)


def _identified_work(dir_fd, name, kind):
    if kind != "work":
        return False
    raw, _ = fsafe.read_at(dir_fd, name + ".brief.md", 1024 * 1024)
    try:
        return bool(raw and frontmatter.parse_document(raw).get("identity"))
    except HarnessError:
        return False


def _brief_provider(dir_fd, name):
    data, _ = fsafe.read_at(dir_fd, name + ".brief.md", 256 * 1024)
    if data is None:
        return None
    try:
        provider = frontmatter.parse_document(data).get("provider")
    except HarnessError:
        return None
    return provider if provider in PROVIDERS else None


def _record_refusal(dir_fd, name, brief, category, message):
    """A `.cli/` holding only `status.json` (spec section 8.1), next to an existing brief."""
    st = fsafe.lstat_at(dir_fd, name + ".brief.md")
    if st is None or not stat.S_ISREG(st.st_mode):
        return Outcome(brief, REFUSED, "%s (not recorded: the brief is not a regular file)"
                       % message)
    status = {
        "state": FAILED, "run_id": None, "provider": _brief_provider(dir_fd, name),
        "started": None, "finished": _now(), "exit_code": None, "category": category,
        "message": events.clean(message, 2000), "activity": None, "log": None,
    }
    try:
        cli_fd = fsafe.make_directory(dir_fd, name + ".cli")
    except FileExistsError:
        return Outcome(brief, EXISTS, "%s.cli/ already exists" % name)
    except OSError as error:
        return Outcome(brief, REFUSED, "%s (not recorded: %s)" % (message, _reason(error)))
    try:
        fsafe.write_new(cli_fd, STATUS, _json(status))
    except OSError as error:
        return Outcome(brief, REFUSED, "%s (could not record it in %s.cli/status.json: %s)"
                       % (message, name, _reason(error)))
    finally:
        os.close(cli_fd)
    return Outcome(brief, REFUSED, message)


def _reserve(dir_fd, name, kind, brief, plan):
    try:
        cli_fd = fsafe.make_directory(dir_fd, name + ".cli")
    except FileExistsError:
        return Outcome(brief, EXISTS, "%s.cli/ already exists" % name)
    except OSError as error:
        return Outcome(brief, START_FAILED, "cannot create %s.cli/: %s" % (name, _reason(error)))
    supervisor = Supervisor(plan, kind, name, os.dup(dir_fd), cli_fd)
    try:
        supervisor.prepare()
    except Exception as error:
        category = getattr(error, "category", events.LAUNCH_ERROR)
        if isinstance(error, AlreadyExists):
            category = events.REFUSED
        if not isinstance(error, HarnessError):
            category = events.LAUNCH_ERROR
        message = _reason(error)
        if category == events.LAUNCH_ERROR:
            message = "could not prepare the run: %s" % message
        supervisor.fail_early(category, message)
        supervisor.close()
        outcome = REFUSED if category in (events.REFUSED, events.MISSING_BINARY) else START_FAILED
        return Outcome(brief, outcome, "%s: %s" % (category, message))
    return supervisor


def _detach(brief, supervisor):
    """Fork the supervisor into a new session, with stdin, stdout and stderr on
    /dev/null (so the calling shell sees `start` end), and wait for it to start the CLI."""
    try:
        read_end, write_end = os.pipe()
    except OSError as error:
        return _not_forked(brief, supervisor, error)
    try:
        pid = os.fork()
    except OSError as error:
        os.close(read_end)
        os.close(write_end)
        return _not_forked(brief, supervisor, error)
    if pid == 0:  # pragma: no cover - runs in the child
        code = 1
        try:
            os.close(read_end)
            os.setsid()
            if os.fork() != 0:
                os._exit(0)
            _become_daemon(supervisor.held_fds() + [write_end])
            supervisor.notify_fd = write_end
            supervisor.supervise(foreground=False)
            code = 0
        except BaseException:
            pass
        finally:
            os._exit(code)
    os.close(write_end)
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass
    reply = _read_reply(read_end, CONFIRM_TIMEOUT)
    os.close(read_end)
    try:
        if reply is None:
            return Outcome(brief, STARTED, "not yet confirmed after %d s; check it with "
                           "status" % CONFIRM_TIMEOUT)
        if reply.startswith(b"R"):
            return Outcome(brief, STARTED)
        if reply.startswith(b"F"):
            category, _, message = reply[1:].decode("utf-8", "replace").partition("\t")
            outcome = REFUSED if category in (events.REFUSED, events.MISSING_BINARY) else START_FAILED
            return Outcome(brief, outcome, "%s: %s" % (category, message.strip()))
        # The supervisor ended without a word: it died before starting the CLI.
        supervisor.fail_early(events.LAUNCH_ERROR, "the supervisor exited before it started "
                              "the CLI")
        return Outcome(brief, START_FAILED, "launch-error: the supervisor exited before it "
                       "started the CLI")
    finally:
        supervisor.close()


def _not_forked(brief, supervisor, error):
    message = "cannot start the supervisor: %s" % _reason(error)
    supervisor.fail_early(events.LAUNCH_ERROR, message)
    supervisor.close()
    return Outcome(brief, START_FAILED, "launch-error: " + message)


def _read_reply(fd, timeout):
    deadline = time.monotonic() + timeout
    data = b""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None if not data else data
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        chunk = os.read(fd, 4096)
        if not chunk:
            return data
        data += chunk
        if data.endswith(b"\n"):
            return data


def _become_daemon(keep):  # pragma: no cover - runs in the child
    null = os.open(os.devnull, os.O_RDWR)
    for target in (0, 1, 2):
        os.dup2(null, target)
    if null > 2:
        os.close(null)
    keep = set(keep) | {0, 1, 2}
    try:
        open_fds = [int(n) for n in os.listdir("/dev/fd")]
    except OSError:
        open_fds = range(3, 1024)
    for fd in open_fds:
        if fd not in keep:
            try:
                os.close(fd)
            except OSError:
                pass
    os.chdir("/")
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)


# -- the supervisor -----------------------------------------------------------------------

class Supervisor:
    """One CLI run, from its fresh `<name>.cli/` to its final `status.json`."""

    def __init__(self, plan, kind, name, dir_fd, cli_fd):
        self.plan = plan
        self.kind = kind
        self.name = name
        self.dir_fd = dir_fd        # the brief's directory
        self.cli_fd = cli_fd        # <name>.cli/
        self.lock_fd = None
        self.events_fd = None
        self.stderr_fd = None
        self.private_fd = None
        self.notify_fd = None
        self.process = None
        self.stream = events.Stream(plan.provider)
        self.status = None
        self.logged = 0
        self.log_capped = False
        self.final = False
        self.mutex = threading.Lock()
        self.done = threading.Event()
        self.signalled = None
        self.saved_signals = {}

    def held_fds(self):
        return [fd for fd in (self.dir_fd, self.cli_fd, self.lock_fd, self.events_fd,
                              self.stderr_fd, self.private_fd) if fd is not None]

    def close(self):
        for attr in ("events_fd", "stderr_fd", "private_fd", "cli_fd", "dir_fd", "lock_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)

    # -- before the CLI -------------------------------------------------------------------

    def prepare(self):
        """Lock, status, command, prompt, logs and run directories, all fresh."""
        self.lock_fd = fsafe.create(self.cli_fd, LOCK)
        fcntl.flock(self.lock_fd, fcntl.LOCK_SH)
        plan = self.plan
        self.status = {
            "state": RUNNING, "run_id": plan.run_id, "provider": plan.provider,
            "kind": self.kind, "brief": os.path.join(os.path.dirname(plan.output_path),
                                                     self.name + ".brief.md"),
            "output": plan.output_path, "output_mode": plan.output_mode,
            "started": _now(), "finished": None, "exit_code": None, "category": None,
            "message": None, "activity": None,
            "log": os.path.join(os.path.dirname(plan.output_path), self.name + ".cli", EVENTS),
            "supervisor_pid": os.getpid(), "cli_pid": None,
        }
        self.write_status()
        fsafe.write_new(self.cli_fd, COMMAND, commands.format_command(plan).encode("utf-8"))
        fsafe.write_new(self.cli_fd, PROMPT, plan.stdin.encode("utf-8"))
        self.events_fd = fsafe.create(self.cli_fd, EVENTS, append=True)
        self.stderr_fd = fsafe.create(self.cli_fd, STDERR, append=True, readable=True)
        commands.create_run_directories(plan)
        self.private_fd = fsafe.open_beneath(plan.data_root, ["runtime", plan.run_id, "private"])
        commands.final_check(plan)
        check_same_directory(self.dir_fd, os.path.dirname(plan.output_path))

    def write_status(self):
        fsafe.replace_atomically(self.cli_fd, STATUS, _json(self.status))

    def fail_early(self, category, message):
        """Record a failure before the CLI ran, then let go of the lock."""
        if self.status is None:
            self.status = {"state": FAILED, "run_id": self.plan.run_id,
                           "provider": self.plan.provider, "kind": self.kind,
                           "started": _now(), "finished": None, "exit_code": None,
                           "activity": None, "log": None}
        self.status.update(state=FAILED, finished=_now(), category=category,
                           message=events.clean(message, 2000))
        if fsafe.lstat_at(self.cli_fd, EVENTS) is None:
            self.status["log"] = None
        try:
            self.write_status()
        except OSError:
            pass
        self._release()

    def _release(self):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None

    def _notify(self, text):
        if self.notify_fd is None:
            return
        try:
            os.write(self.notify_fd, text.encode("utf-8", "replace") + b"\n")
            os.close(self.notify_fd)
        except OSError:
            pass
        self.notify_fd = None

    # -- the run --------------------------------------------------------------------------

    def supervise(self, foreground):
        try:
            started = self._spawn()
        except Exception as error:  # nothing must stop the final status
            started = False
            self._finish_failure(events.LAUNCH_ERROR, "supervisor error: %s" % _reason(error))
        if not started:
            return
        self._notify("R")
        self._install_signals(foreground)
        try:
            self._follow()
            self._finish()
        except Exception as error:
            if not self.final:
                self._kill_group()
                self._finish_failure(events.CRASH, "supervisor error: %s: %s" % (
                    type(error).__name__, _reason(error)))
        finally:
            self._restore_signals()

    def _spawn(self):
        plan = self.plan
        # The CLI's own hold on the lock: a second open file description, so the lock stays
        # held while the CLI lives even if this supervisor dies, and the CLI releasing its
        # hold cannot release ours.
        cli_lock = os.open(LOCK, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self.cli_fd)
        try:
            if os.fstat(cli_lock)[1:3] != os.fstat(self.lock_fd)[1:3]:
                raise HarnessError("lock was replaced")
            fcntl.flock(cli_lock, fcntl.LOCK_SH)
            try:
                self.process = subprocess.Popen(
                    plan.argv, cwd=plan.cwd, env=plan.env, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=self.stderr_fd, close_fds=True,
                    pass_fds=(cli_lock,), start_new_session=True,
                )
            except (FileNotFoundError, PermissionError) as error:
                self._finish_failure(events.MISSING_BINARY, "cannot run %s: %s"
                                     % (show_path(plan.argv[0]), _reason(error)))
                return False
            except OSError as error:
                self._finish_failure(events.LAUNCH_ERROR, "cannot start %s: %s"
                                     % (show_path(plan.argv[0]), _reason(error)))
                return False
        finally:
            os.close(cli_lock)
        self.status["cli_pid"] = self.process.pid
        self.status["runner_spawn"] = runnerclock.sample()
        self.status["supervisor_pid"] = os.getpid()
        self.status["activity"] = {"time": _now(), "summary": "CLI started"}
        self._write_status_quietly()
        writer = threading.Thread(target=self._feed_stdin, daemon=True)
        writer.start()
        return True

    def _feed_stdin(self):
        try:
            self.process.stdin.write(self.plan.stdin.encode("utf-8"))
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass

    def _install_signals(self, foreground):
        def forward(signum, _frame):
            self.signalled = signum
            self._signal_group(signal.SIGTERM)
        signals = [signal.SIGTERM]
        if foreground:
            signals += [signal.SIGINT, signal.SIGHUP]
        for signum in signals:
            try:
                self.saved_signals[signum] = signal.signal(signum, forward)
            except ValueError:  # not the main thread
                pass

    def _restore_signals(self):
        for signum, handler in self.saved_signals.items():
            try:
                signal.signal(signum, handler)
            except (ValueError, TypeError):
                pass
        self.saved_signals = {}

    def _follow(self):
        reader = threading.Thread(target=self._read_stdout, daemon=True)
        reader.start()
        keeper = threading.Thread(target=self._keep_activity, daemon=True)
        keeper.start()
        try:
            self.process.wait()
            self.status["runner_exit"] = runnerclock.sample()
            self._kill_group()
            reader.join(READER_GRACE)
        finally:
            self.done.set()

    def _read_stdout(self):
        fd = self.process.stdout.fileno()
        buffer = b""
        skipping = False
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            self._log(chunk)
            buffer += chunk
            while True:
                cut = buffer.find(b"\n")
                if cut < 0:
                    break
                line, buffer = buffer[:cut], buffer[cut + 1:]
                if skipping:
                    skipping = False
                    continue
                self._event(line)
            if len(buffer) > events.MAX_EVENT_BYTES:
                if not skipping:
                    self.stream.oversized(buffer[:4096])
                skipping = True
                buffer = b""
        if buffer and not skipping:
            self._event(buffer)

    def _log(self, chunk):
        if self.log_capped:
            return
        if self.logged + len(chunk) > MAX_LOG_BYTES:
            self.log_capped = True
            chunk = b'\n{"type":"harness.log_capped"}\n'
        try:
            fsafe.write_all(self.events_fd, chunk)
            self.logged += len(chunk)
        except OSError:
            self.log_capped = True

    def _event(self, line):
        try:
            self.stream.feed(line)
        except Exception:  # whatever one line does, reading and logging go on
            self.stream.ignored += 1

    def _keep_activity(self):
        """Write the latest activity to status.json at most every ACTIVITY_INTERVAL
        seconds, until the final status is written."""
        written = None
        while not self.done.wait(ACTIVITY_INTERVAL):
            activity = self.stream.activity
            if activity is not None and activity != written:
                self._write_activity(activity)
                written = activity

    def _write_activity(self, activity):
        with self.mutex:
            if self.final:
                return
            when, summary = activity
            self.status["activity"] = {"time": when, "summary": summary}
            self._write_status_quietly()

    def _write_status_quietly(self):
        try:
            self.write_status()
        except OSError:
            pass  # activity is display only; a final write is retried in _finish

    def _signal_group(self, signum):
        if self.process is None:
            return
        try:
            os.killpg(self.process.pid, signum)
        except OSError:
            pass

    def _kill_group(self):
        """Stop what is left of the CLI's process group once the CLI itself has exited."""
        if self.process is None:
            return
        self._signal_group(signal.SIGTERM)
        deadline = time.monotonic() + GROUP_GRACE
        while time.monotonic() < deadline:
            try:
                os.killpg(self.process.pid, 0)
            except OSError:
                return
            time.sleep(0.05)
        self._signal_group(signal.SIGKILL)

    # -- the outcome ----------------------------------------------------------------------

    def _stderr_tail(self):
        try:
            size = os.fstat(self.stderr_fd).st_size
            start = max(0, size - MAX_STDERR_TAIL)
            return os.pread(self.stderr_fd, MAX_STDERR_TAIL, start)
        except OSError:
            return b""

    def _response(self):
        """The final response: Claude's `result`; Codex's `-o` file in `private/`, else
        its last agent message."""
        if self.plan.provider == "codex":
            data, _ = fsafe.read_at(self.private_fd, commands.RESPONSE_FILE,
                                    outputs.MAX_OUTPUT_BYTES * 4)
            if data is not None:
                return data.decode("utf-8", "replace")
        return self.stream.response()

    def _finish(self):
        code = self.process.returncode
        signal_number = -code if code is not None and code < 0 else None
        response = self._response()
        if response is not None:
            try:
                fsafe.write_new(self.cli_fd, RESPONSE, response.encode("utf-8", "replace"))
            except OSError:
                pass
        if self.signalled is not None:
            self._finish_failure(events.CRASH, "the launcher was stopped by signal %d and "
                                 "stopped the CLI" % self.signalled, code)
            return
        if code == 0 and self.stream.succeeded():
            ok, message = self._check_output(response)
            if ok:
                self._finish_success(message, code)
            else:
                self._finish_failure(events.INVALID_OUTPUT, message, code)
            return
        category, message = self.stream.classify(code, signal_number, self._stderr_tail())
        self._finish_failure(category, message, code)

    def _check_output(self, response):
        target = self.name + ".md"
        if self.plan.output_mode == "return":
            if response is None:
                return False, "the CLI gave no final response"
            text = outputs.captured_text(response)
            data = text.encode("utf-8")
            ok, why = outputs.check_output(data, self.kind)
            if not ok:
                return False, "the final response is not a valid output: %s" % why
            try:
                temp = fsafe.write_temporary(self.cli_fd, CAPTURE, data, 0o644)
            except OSError as error:
                return False, "cannot write the output: %s" % _reason(error)
            try:
                fsafe.install_new(self.cli_fd, temp, self.dir_fd, target)
            except FileExistsError:
                return False, ("something appeared at the output path %s during the run; it "
                               "was not written" % target)
            except OSError as error:
                return False, "cannot write the output: %s" % _reason(error)
            return True, why
        data, problem = fsafe.read_at(self.dir_fd, target, outputs.MAX_OUTPUT_BYTES)
        if data is None:
            if problem == "missing":
                return False, "the run wrote no output file %s" % target
            return False, "the output file %s is %s" % (target, problem)
        ok, why = outputs.check_output(
            data, self.kind, _identified_work(self.dir_fd, self.name, self.kind))
        if not ok:
            return False, "the output file %s is not valid: %s" % (target, why)
        return True, why

    def _finish_success(self, message, code):
        self._final_status(SUCCEEDED, None, message, code)

    def _finish_failure(self, category, message, code=None):
        moved = None
        try:
            moved = fsafe.rename_aside(self.dir_fd, self.name + ".md",
                                       "%s.incomplete-%s.md" % (self.name, _stamp()))
        except OSError:
            pass
        if moved:
            message = "%s; the output file was renamed %s" % (message, moved)
        self._final_status(FAILED, category, message, code)

    def _final_status(self, state, category, message, code):
        with self.mutex:
            self.final = True
            if self.stream.activity is not None:
                when, summary = self.stream.activity
                self.status["activity"] = {"time": when, "summary": summary}
            self.status.update(state=state, finished=_now(), exit_code=code,
                               category=category, message=events.clean(message, 2000),
                               events=self.stream.events, ignored_lines=self.stream.ignored)
            for attempt in range(3):
                try:
                    self.write_status()
                    break
                except OSError:
                    time.sleep(0.1)
        self._release()
        self._notify("F%s\t%s" % (category, events.clean(message, 600)))


# -- status and wait ----------------------------------------------------------------------

class Report:
    def __init__(self, brief, state, provider=None, activity=None, category=None,
                 message=None, log=None):
        self.brief = brief
        self.state = state
        self.provider = provider
        self.activity = activity
        self.category = category
        self.message = message
        self.log = log

    def text(self):
        def value(v, limit=events.MAX_SUMMARY):
            return "null" if v is None or v == "" else events.clean(v, limit)
        activity = None
        if isinstance(self.activity, dict):
            when = self.activity.get("time")
            summary = self.activity.get("summary")
            if isinstance(when, str) or isinstance(summary, str):
                activity = "%s %s" % (when if isinstance(when, str) else "?",
                                      summary if isinstance(summary, str) else "")
        lines = [
            "run: %s" % show_path(self.brief),
            "state: %s" % self.state,
            "provider: %s" % value(self.provider),
            "activity: %s" % value(activity, events.MAX_SUMMARY + 40),
            "category: %s" % value(self.category),
            "message: %s" % value(self.message, 2000),
            "log: %s" % ("null" if self.log is None else show_path(self.log)),
        ]
        return "\n".join(lines) + "\n"


def _lock_held(cli_fd):
    """True, False, or None when the lock cannot be tested."""
    try:
        fd = os.open(LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=cli_fd)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError as error:
        if error.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
            return True
        return None
    finally:
        os.close(fd)  # also releases a lock just taken


def _read_status(cli_fd):
    data, _ = fsafe.read_at(cli_fd, STATUS, MAX_STATUS_BYTES)
    if data is None:
        return None
    try:
        value = json.loads(data.decode("utf-8"))
    except Exception:  # written by the launcher, but the orchestrator can replace it
        return None
    return value if isinstance(value, dict) else None


def report(brief):
    """Classify one brief's CLI run from files alone (spec section 11.1). Reads only."""
    directory, name, kind = stem_paths(brief)
    try:
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        return Report(brief, ANOMALY, message="cannot open the brief's directory: %s"
                      % _reason(error))
    try:
        cli = fsafe.lstat_at(dir_fd, name + ".cli")
        output = fsafe.lstat_at(dir_fd, name + ".md")
        if cli is None:
            if output is None:
                return Report(brief, NOT_STARTED, message="no %s.cli/ and no output" % name)
            return Report(brief, ANOMALY, message="an output file but no %s.cli/ "
                          "(spec section 11.1, anomalies)" % name)
        if not stat.S_ISDIR(cli.st_mode):
            return Report(brief, ANOMALY, message="%s.cli is not a directory" % name)
        try:
            cli_fd = os.open(name + ".cli", fsafe.DIR_FLAGS, dir_fd=dir_fd)
        except OSError as error:
            return Report(brief, ANOMALY, message="cannot open %s.cli/: %s"
                          % (name, _reason(error)))
        try:
            return _classify(brief, dir_fd, cli_fd, name, kind, directory)
        finally:
            os.close(cli_fd)
    finally:
        os.close(dir_fd)


def _classify(brief, dir_fd, cli_fd, name, kind, directory):
    held = _lock_held(cli_fd)       # first the lock, then status.json (see the module doc)
    status = _read_status(cli_fd)
    log = os.path.join(directory, name + ".cli", EVENTS)
    if fsafe.lstat_at(cli_fd, EVENTS) is None:
        log = None
    if status is None:
        if held is False:
            return Report(brief, INTERRUPTED, message="no readable status.json and nobody "
                          "holds the lock", log=log)
        return Report(brief, RUNNING, message="status.json not readable yet", log=log)
    provider = status.get("provider")
    activity = status.get("activity")
    state = status.get("state")
    category = status.get("category")
    message = status.get("message")
    common = dict(provider=provider, activity=activity, log=log)
    if state == SUCCEEDED:
        data, problem = fsafe.read_at(dir_fd, name + ".md", outputs.MAX_OUTPUT_BYTES)
        if data is None:
            return Report(brief, FAILED, category=events.INVALID_OUTPUT,
                          message="status.json says succeeded, but the output file is %s"
                          % problem, **common)
        ok, why = outputs.check_output(data, kind, _identified_work(dir_fd, name, kind))
        if not ok:
            return Report(brief, FAILED, category=events.INVALID_OUTPUT,
                          message="status.json says succeeded, but the output file is no "
                          "longer valid: %s" % why, **common)
        return Report(brief, SUCCEEDED, message=message, **common)
    if state == FAILED:
        if category not in events.CATEGORIES:
            category = events.CRASH
        return Report(brief, FAILED, category=category, message=message, **common)
    if held is True:
        return Report(brief, RUNNING, **common)
    if held is None:
        return Report(brief, RUNNING, message="the lock cannot be tested here; assuming "
                      "it is still running", **common)
    return Report(brief, INTERRUPTED, message="the supervisor and the CLI are gone and no "
                  "result was recorded", **common)


def exit_code(reports):
    states = [r.state for r in reports]
    if RUNNING in states:
        return EXIT_RUNNING
    if all(s == SUCCEEDED for s in states):
        return EXIT_SUCCEEDED
    return EXIT_FAILED


def wait(briefs_, timeout, poll=0.25, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + timeout
    while True:
        reports = [report(b) for b in briefs_]
        if exit_code(reports) != EXIT_RUNNING or clock() >= deadline:
            return reports
        sleep(min(poll, max(0.0, deadline - clock())))
