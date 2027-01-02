"""Project journal. Only this module publishes project evidence."""
from contextlib import contextmanager
import hashlib
import os
import re
import secrets

from . import files, frontmatter, fsafe, locations, snapshots, timing
from .errors import HarnessError
from .evidence import checks, encode, load, put, require

LOG = "decisions.md"
VIEW = "obligations.md"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(value):
    return digest(encode(value).encode())


def markdown(title, value):
    return ("# " + title + "\n\n    " + encode(value) + "\n").encode()


def read(fd, name):
    data, error = fsafe.read_at(fd, name, files.MAX_FILE_BYTES)
    require(error == "missing" or (not error and fsafe.lstat_at(fd, name).st_nlink == 1),
            "unsafe project evidence " + name)
    return data


def delegated(rules, scope):
    require(isinstance(rules, list), "expected authority list")
    matches = []
    for rule in rules:
        require(isinstance(rule, dict) and set(rule) == set(scope) | {"mode"}
                and rule["mode"] in ("delegate", "owner"), "invalid authority rule")
        if all(rule[k] in (v, "*") for k, v in scope.items()):
            matches.append(rule)
    return (scope["action"] not in ("assign", "close", "reopen")
            and len(matches) == 1 and matches[0]["mode"] == "delegate")


class Register:
    def __init__(self, job, fd, recover):
        self.job, self.fd = job, fd
        self.raw = read(fd, LOG)
        self.view = read(fd, VIEW)
        self.items, self.pending, self.changes = {}, {}, {}
        self.events = []
        if self.raw is None:
            require(self.view is None, "missing decisions")
            self.project = job.project + "/" + secrets.token_hex(16)
            return
        data = load(self.raw.split(b"\n\n    ", 1)[1])
        self.project = data["project"]
        require(re.fullmatch(re.escape(job.project) + "/[a-f0-9]{32}", self.project)
                and data["events"], "wrong project history")
        previous = None
        for event in data["events"]:
            if event == data["events"][-1] and self.events:
                previous = self.render()
            self.replay(event)
        require(self.raw == self.journal(), "invalid decision history")
        if self.view != self.render():
            require(recover and self.view == previous, "unfinished project transition, check --recover")
            put(fd, VIEW, self.render(), self.view)
            self.view = self.render()

    def journal(self):
        return markdown("Decisions", dict(project=self.project, events=self.events))

    def render(self):
        return markdown("Obligations", dict(head=self.events[-1]["id"], items=self.items))

    def replay(self, event):
        body = dict(event)
        key = body.pop("id")
        job, p = body["job"], body["proposal"]
        require(key == identity(body) and body["project"] == self.project
                and body["parent"] == (self.events[-1]["id"] if self.events else None)
                and locations.JOB_ID.fullmatch(job), "broken project history")
        pending = self.pending.get(job)
        result = body["result"]
        if result == "withdraw":
            require(pending and p == dict(action="withdraw", request=pending["id"]),
                    "unknown pending request")
            del self.pending[job]
        else:
            scope = self.scope(job, p)
            allowed = delegated(body["rules"], scope)
            if pending:
                require(result == "owner" and body["approval"] == pending["id"]
                        and p == pending["proposal"] and body["rules"] == pending["rules"],
                        "stale approval")
                del self.pending[job]
            elif allowed:
                require(result == "delegate", "wrong delegated decision")
            else:
                require(result == "request", "missing authority")
                self.pending[job] = event
            if result != "request":
                self.update(job, p, key)
        self.events.append(event)

    def submit(self, proposal):
        job = self.job.job_id
        config = frontmatter.parse_document(read(self.fd, "project.md"))
        rules = config.get("authority", [])
        pending = self.pending.get(job)
        body = dict(project=self.project, parent=self.events[-1]["id"] if self.events else None,
                    job=job, proposal=proposal, rules=rules)
        if proposal["action"] == "withdraw":
            body.update(result="withdraw")
        elif pending:
            require(pending["proposal"] == proposal and rules == pending["rules"],
                    "withdraw stale request " + pending["id"])
            require(config.get("owner_approval") == pending["id"],
                    "owner approval required " + pending["id"])
            body.update(result="owner", approval=pending["id"])
        else:
            allowed = delegated(rules, self.scope(job, proposal))
            body.update(result="delegate" if allowed else "request")
        event = dict(body, id=identity(body))
        self.replay(event)
        journal, view = self.journal(), self.render()
        require(max(len(journal), len(view)) <= files.MAX_FILE_BYTES, "project evidence full")
        require(os.path.samestat(os.fstat(self.fd), os.stat(self.job.project_dir,
                follow_symlinks=False)), "project moved")
        put(self.fd, LOG, journal, self.raw)
        put(self.fd, VIEW, view, self.view)
        self.raw, self.view = journal, view
        require(event["result"] != "request", "owner approval required " + event["id"])
        return event


@contextmanager
def register(job, recover=False):
    fd = fsafe.open_beneath(job.projects_root, [job.project])
    try:
        timing.lock(fd)
        yield Register(job, fd, recover)
    except (KeyError, ValueError, IndexError, TypeError, AttributeError, RecursionError) as exc:
        raise HarnessError("invalid project evidence: " + str(exc))
    finally:
        os.close(fd)
