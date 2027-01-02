"""Project journal. Only this module publishes project evidence."""
from contextlib import contextmanager
import fcntl
import hashlib
import os
import re
import secrets

from . import files, frontmatter, fsafe, locations, snapshots, timing
from .errors import HarnessError
from .evidence import checks, document, encode, load, put, require

MARKER = "project-history.md"
LOG = "decisions.md"
VIEW = "obligations.md"


class Busy(HarnessError):
    """Contention is transient, not a job failure."""


class NeedsOwner(HarnessError):
    """A persisted proposal awaits the owner's ruling."""


def owner_ids(config, name):
    values = config.get(name, [])
    require(isinstance(values, list) and all(isinstance(v, str) and
            re.fullmatch("[0-9a-f]{64}", v) for v in values), "invalid config.md " + name)
    return set(values)


def approved(config, key):
    return config.get("owner_approval") == key or key in owner_ids(config, "owner_approvals")


def unassigned(items):
    return [key for key, v in items.items() if v["state"] != "closed"
            and not (v["owner"] and v["jobs"] and v["milestones"])]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(value):
    return digest(encode(value).encode())


def markdown(title, value):
    return ("# " + title + "\n\n    " + encode(value) + "\n").encode()


def source(job, path):
    parts = path.split("/")
    fd = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id, *parts[:-1]])
    try:
        task_record = (len(parts) == 3 and parts[0] == "tasks" and
                       locations.TASK_ID.fullmatch(parts[1]) and parts[2] == "record.md")
        data = read(fd, parts[-1], task_record=task_record)
        require(data is not None, "missing project citation")
        return data
    finally:
        os.close(fd)


def read(fd, name, *, task_record=False):
    data, error = fsafe.read_at(fd, name, files.MAX_FILE_BYTES)
    if error == "missing":
        return None
    st = fsafe.lstat_at(fd, name)
    require(not error and st, "unsafe project evidence " + name)
    if st.st_nlink != 1:
        # A concurrent book may have linked a complete record but not yet
        # removed its temporary. Only book may finish that publication.
        require(task_record and (installation_link(fd, name, st) or single_again(fd, name, st)),
                "unsafe project evidence " + name)
    return data


def owner_config(job):
    fd = fsafe.open_beneath(job.data_root, [])
    try:
        data = read(fd, "config.md")
        require(data, "missing owner configuration")
        return frontmatter.parse_document(data)
    finally:
        os.close(fd)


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


def members(p):
    if "additional" not in p:
        return [p]
    first = dict(p)
    rest = first.pop("additional")
    require(first["action"] == "defer" and isinstance(rest, list) and
            all(x["action"] == "defer" and x["task"] == first["task"] and "additional" not in x
                for x in rest), "invalid batch")
    require(len({x["id"] for x in [first] + rest}) == len(rest) + 1, "duplicate carry")
    return [first] + rest


def single_again(fd, name, st):
    current = fsafe.lstat_at(fd, name)
    return current and current.st_nlink == 1 and os.path.samestat(st, current)


def installation_link(fd, name, st):
    if st and st.st_nlink == 2:
        for tmp in os.listdir(fd):
            if re.fullmatch(r"[.]" + re.escape(name) + r"[.]tmp-[a-f0-9]{12}", tmp):
                other = fsafe.lstat_at(fd, tmp)
                if other and os.path.samestat(st, other):
                    return True
    return False


def recover_link(fd, name):
    if installation_link(fd, name, fsafe.lstat_at(fd, name)):
        data, error = fsafe.read_at(fd, name, files.MAX_FILE_BYTES)
        require(not error, "unsafe interrupted register")
        put(fd, name, data, data)


def compact(items, head):
    # Never embed model-authored ruling prose or unbounded history in a launch.
    refs = {key: {k: item[k] for k in ("revision", "job", "ref", "generation",
                                      "sha256", "resolved_ref", "severity", "condition")}
            for key, item in items.items()}
    if len(encode(refs).encode("ascii", "backslashreplace")) > 8192:
        return {"snapshot": head, "count": len(refs)}
    return refs


def handoff_pages(items, head):
    """Generate stable, byte-bounded pages without mutable archive locations."""
    require(re.fullmatch("[0-9a-f]{64}", head), "invalid handoff head")
    prefix = "handoffs/" + head + "/"
    fields = ("revision", "job", "ref", "generation", "sha256", "severity", "condition")
    pages, lines, size = {}, [], 3

    def flush():
        pages[prefix + str(len(pages) + 1) + ".json"] = b"{" + b",\n".join(lines) + b"}\n"

    for key, item in sorted(items.items()):
        line = (encode(key) + ": " + encode({k: item[k] for k in fields})).encode()
        require(len(line) + 3 <= files.MAX_FILE_BYTES, "oversized handoff item")
        if size + len(line) > files.MAX_FILE_BYTES:
            flush()
            lines, size = [], 3
        lines.append(line)
        size += len(line) + 2
    if lines:
        flush()
    return pages


def covers(brief, p, reg):
    risks = brief.get("obligations", {})
    if "snapshot" in risks:
        risks = reg.at(risks["snapshot"], brief["job"])
    return risks.get(p["id"], {}).get("revision") == p["previous"]


class Register:
    def scope(self, job, p):
        action = p["action"]
        require(isinstance(p["reason"], str) and p["reason"].strip(), "missing rationale")
        if action == "defer":
            task, severity = p["task"], p["ref"].split("#")[1][0]
            require(p["id"] == identity([self.project, job, p["ref"], p["generation"]])
                    and p["id"] not in self.items, "duplicate risk")
        elif action == "amend":
            task, severity = p["task"], "-"
            require(type(p.get("replace_checks", False)) is bool
                    and (not p.get("replace_checks") or p["required"]), "invalid check replacement")
            require(set(p) - {"replace_checks"} == {"task", "action", "previous", "urgent", "reason", "supersedes",
                    "replacement", "rechecks", "plan", "contract", "obsolete", "required"} and type(p["urgent"]) is bool
                    and p["replacement"].strip() and p["supersedes"].strip()
                    and isinstance(p["rechecks"], list) and p["rechecks"]
                    and all(c.strip() and not frontmatter._FORBIDDEN.search(encode(c))
                            for c in p["rechecks"]), "invalid amendment or recheck name")
            chain = self.changes.get((job, task), [])
            require(p["previous"] == (chain[-1]["id"] if chain else None), "stale amendment")
        else:
            require(p.get("id") in self.items, "unknown obligation ID")
            item = self.items[p["id"]]
            task, severity = item["task"], item["severity"]
            require(p["previous"] == item["revision"], "stale risk")
            require((item["state"] == "closed") == (action == "reopen"), "wrong disposition")
            extra = {"assign": {"owner", "jobs", "milestones", "condition"},
                     "severity": {"severity"}, "close": {"review", "observation"},
                     "reopen": set()}
            require(set(p) == {"action", "id", "previous", "reason"} | extra[action],
                    "invalid action fields")
            if action == "assign":
                for name, pattern in (("jobs", locations.JOB_ID), ("milestones", locations.SLUG)):
                    values = p[name]
                    require(isinstance(values, list) and len(values) == len(set(values))
                            and all(pattern.fullmatch(v) for v in values), "invalid targets")
                require(p["condition"].strip() and p["owner"].strip(), "missing assignment")
            if action == "severity":
                require(p["severity"] in list("CHML"), "invalid severity")
            if action == "close":
                require(job in item["jobs"], "unassigned verification job")
        return dict(action=action, job=job, task=task, severity=severity)

    def allowed(self, job, proposal, rules, pin):
        scopes = [self.scope(job, p) for p in members(proposal)]
        if proposal["action"] == "severity" and self.items[proposal["id"]]["job"] != job:
            return False
        return (not proposal.get("replace_checks") and pin == identity(rules)
                and all(delegated(rules, scope) for scope in scopes))

    def update(self, job, p, key):
        action = p["action"]
        if action == "amend":
            self.changes.setdefault((job, p["task"]), []).append(dict(p, id=key))
            return
        if action == "defer":
            level = p["ref"].split("#")[1][0]
            self.items[p["id"]] = dict(p, job=job, state="deferred", owner=None,
                                       severity=level, history=[level], jobs=[], milestones=[],
                                       condition="independent verification and owner acceptance")
        item = self.items[p["id"]]
        item["revision"] = key
        if action == "severity":
            item["severity"] = p["severity"]
            item["history"].append(p["severity"])
        elif action == "assign":
            item.update({k: p[k] for k in ("owner", "jobs", "milestones", "condition")})
        elif action == "close":
            item.update(state="closed", closure=dict(p, job=job))
        elif action == "reopen":
            item.update(state="reopened", challenge=p["reason"])

    def relevant(self, job=None):
        job = job or self.job.job_id
        return {k: v for k, v in self.items.items() if v["state"] != "closed"
                and (not v["jobs"] or job in v["jobs"] or v["job"] == job)}

    def at(self, head, job):
        if self.events and head == self.events[-1]["id"]:
            return self.relevant(job)
        past = object.__new__(Register)
        past.project, past.config, past.job = self.project, self.config, self.job
        past.events, past.items, past.pending, past.changes = [], {}, {}, {}
        for event in self.events:
            past.replay(event)
            if event["id"] == head:
                return past.relevant(job)
        raise HarnessError("unknown obligation snapshot")

    def located(self, items):
        # Physical paths can change after a reset. Never store them in the
        # hashed projection or use them in place of the original citation.
        return {k: dict(v, resolved_ref=self.locations[k]) for k, v in items.items()}

    def summary(self):
        return compact(self.located(self.relevant()), self.events[-1]["id"] if self.events else None)

    def check_handoff(self, brief):
        risks = brief.get("obligations", {})
        if "pages" not in risks:
            return
        head = risks["snapshot"]
        if head not in self.checked_pages:
            items = self.at(head, self.job.job_id)
            pages = handoff_pages(items, head)
            require(pages and all(source(self.job, path) == raw for path, raw in pages.items()),
                    "missing or changed handoff pages")
            self.checked_pages[head] = dict(snapshot=head, count=len(items), pages=len(pages))
        require(self.checked_pages[head] == risks, "wrong handoff snapshot")

    def validate_sources(self):
        from .audit import Audit, finding_ids
        inventories, sources, headings = {}, {}, {}
        self.locations = {}
        for event, p in ((e, m) for e in self.events for m in members(e["proposal"])):
            if event["result"] == "request" or p["action"] not in ("defer", "close"):
                continue
            job = locations.Job(self.job.data_root, self.job.project, event["job"])
            locations.locate_job(job.data_root, job.path)
            ref, _, heading = p.get("ref", p.get("review")).partition("#")
            task = ref.split("/")[1]
            require(locations.TASK_ID.fullmatch(task) and ref.startswith("tasks/" + task + "/attempts/"),
                    "bad source task")
            pin = p if heading else p["observation"]
            key = job.path, task
            if key not in inventories:
                audit = Audit(job.path)
                inventories[key] = list(audit.usage_inventory(task))
                require(not audit.errors, "invalid source inventory")
            matches = [path for path, b, r in inventories[key]
                       if r == "succeeded" and b.get("identity") == pin["generation"]
                       and b["run"] == "review" and b["output"] == ref]
            require(len(matches) == 1, "lost review generation")

            def cached(path):
                if (job.path, path) not in sources:
                    sources[job.path, path] = source(job, path)
                return sources[job.path, path]

            data = cached(matches[0][:-9] + ".md")
            require(digest(cached(matches[0])) == pin["brief_sha256"], "changed review brief")
            require(digest(data) == pin["sha256"], "changed review")
            if heading:
                self.locations[p["id"]] = matches[0][:-9] + ".md#" + heading
                if p["decision_sha256"]:
                    decision = matches[0].rsplit("/", 2)[0] + "/decision.md"
                    require(digest(cached(decision)) == p["decision_sha256"],
                            "changed disposition evidence")
                if pin["sha256"] not in headings:
                    headings[pin["sha256"]] = finding_ids(data.decode())
                require(headings[pin["sha256"]][heading] == 1, "lost heading")
            else:
                verify_report(data, p)
                brief = frontmatter.parse_document(source(job, matches[0]))
                require(covers(brief, p, self),
                        "closure outside approved scope")

    def check_records(self):
        # Consult only published records, never another job's active reviewer group.
        def names(parts):
            try:
                fd = fsafe.open_beneath(self.job.projects_root, [self.job.project, "jobs"] + parts)
            except FileNotFoundError:
                return []
            try:
                return os.listdir(fd)
            finally:
                os.close(fd)

        for name in names([]):
            if not locations.JOB_ID.fullmatch(name):
                continue
            job = locations.Job(self.job.data_root, self.job.project, name)
            for task in names([name, "tasks"]):
                if not locations.TASK_ID.fullmatch(task):
                    continue
                for path in names([name, "tasks", task]):
                    if re.fullmatch(r"record(?:[.]reset-\d{8}-\d{4,6})?[.]md", path):
                        record = frontmatter.parse_document(source(job, "tasks/" + task + "/" + path))
                        if {"project_version", "obligations", "handoff"}.intersection(record):
                            require("obligations" in record and "handoff" in record,
                                    "incomplete project record")
                        for key in record.get("obligations", []):
                            require(key in self.items, "missing project history for " + key)
                            item = self.items[key]
                            require(item["job"] == name and item["task"] == task
                                    and item["ref"] in record["carried_findings"],
                                    "register disagrees with source record")

    def __init__(self, job, fd, recover):
        self.job, self.fd = job, fd
        self.pages = []
        self.checked_pages = {}
        self.offset = 0
        if recover:
            for name in (LOG, VIEW, MARKER):
                recover_link(fd, name)
        self.marker = read(fd, MARKER)
        self.raw = read(fd, LOG)
        self.view = read(fd, VIEW)
        self.items, self.pending, self.changes = {}, {}, {}
        self.events = []
        self.config = owner_config(job) if self.raw else {}
        if self.view and not self.view.startswith(b"# Obligations\n\n    "):
            raise HarnessError("foreign obligations.md: preserve prose under another name before upgrade")
        if self.raw is None:
            require(self.view is None and self.marker is None, "missing project decisions, restore registers")
            self.project = job.project + "/" + secrets.token_hex(16)
            return
        require(self.raw.startswith(b"# Decisions\n\n    "),
                "foreign decisions.md: preserve prose under another name before upgrade")
        data = load(self.raw.split(b"\n\n    ", 1)[1])
        self.project = data["project"]
        require(re.fullmatch(re.escape(job.project) + "/[a-f0-9]{32}", self.project)
                and data["events"], "wrong project history")
        require(self.marker in (None, self.witness()), "wrong project namespace")
        blocks = [data["events"]]
        while data.get("archive"):
            key = data["archive"]
            require(re.fullmatch("[a-f0-9]{64}", key) and len(blocks) < 1024,
                    "invalid decision archive")
            name = "decisions-" + key + ".md"
            if recover:
                recover_link(fd, name)
            page = read(fd, name)
            require(page and digest(page) == key, "missing or altered decision archive")
            self.pages.append(name)
            data = load(page.split(b"\n\n    ", 1)[1])
            require(data["project"] == self.project and data["events"], "wrong archive")
            blocks.append(data["events"])
            self.offset += len(data["events"])
        previous = None
        for event in (e for block in reversed(blocks) for e in block):
            if event is blocks[0][-1] and self.events:
                previous = self.render()
            self.replay(event)
        require(self.raw == self.journal(), "invalid decision history")
        if self.view != self.render():
            require(recover and self.view == previous, "unfinished project transition, check --recover")
            self.validate_sources()
            put(fd, VIEW, self.render(), self.view)
            self.view = self.render()

        if recover and not self.marker:
            self.install_witness()

    def witness(self):
        return markdown("Project history", self.project)

    def install_witness(self):
        put(self.fd, MARKER, self.witness(), self.marker)
        self.marker = self.witness()

    def journal(self):
        data = dict(project=self.project, events=self.events[self.offset:])
        if self.pages:
            data["archive"] = self.pages[0][10:-3]
        return markdown("Decisions", data)

    def render(self):
        head = self.events[-1]["id"]
        view = markdown("Obligations", dict(head=head, items=self.items))
        if len(view) > files.MAX_FILE_BYTES:
            return markdown("Obligations", dict(head=head, count=len(self.items),
                            items_sha256=identity(self.items), read="project --show"))
        return view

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
            require(pending and p.get("request") == pending["id"] and p.get("action") == "withdraw"
                    and set(p) == {"action", "request", "reason"} and p["reason"].strip()
                    and pending["id"] in owner_ids(self.config, "owner_withdrawals"),
                    "withdrawal needs owner_withdrawals in config.md and a reason")
            del self.pending[job]
        else:
            allowed = self.allowed(job, p, body["rules"], body["pin"])
            if pending:
                require(result == "owner" and body["approval"] == pending["id"]
                        and p == pending["proposal"] and body["rules"] == pending["rules"]
                        and body["pin"] == pending["pin"] and approved(self.config, pending["id"]),
                        "stale approval or missing config.md authorization " + pending["id"])
                del self.pending[job]
            elif allowed:
                active = self.config.get("authority_pins", {}).get(self.job.project)
                require(result == "delegate" and (active == body["pin"] or
                        key in owner_ids(self.config, "delegation_history")),
                        "delegation absent from owner configuration for event " + key)
            else:
                require(result == "request", "missing authority")
                self.pending[job] = event
            if result != "request":
                for member in members(p):
                    self.update(job, member, key)
        self.events.append(event)

    def submit(self, proposal):
        job = self.job.job_id
        rules = frontmatter.parse_document(read(self.fd, "project.md")).get("authority", [])
        config = self.config = owner_config(self.job)
        pin = config.get("authority_pins", {}).get(self.job.project)
        pending = self.pending.get(job)
        body = dict(project=self.project, parent=self.events[-1]["id"] if self.events else None,
                    job=job, proposal=proposal, rules=rules, pin=pin)
        if proposal["action"] == "withdraw":
            body.update(result="withdraw")
        elif pending:
            require(pending["proposal"] == proposal and rules == pending["rules"],
                    "withdraw stale request " + pending["id"])
            if not approved(config, pending["id"]):
                raise NeedsOwner("owner approval required " + pending["id"])
            body.update(result="owner", approval=pending["id"])
        else:
            allowed = self.allowed(job, proposal, rules, pin)
            body.update(result="delegate" if allowed else "request")
        if proposal["action"] == "amend":
            chain = self.changes.get((job, proposal["task"]), [])
            require(len(document(dict(amendments=chain + [dict(proposal, id="0"*64)]), "")) < 98304,
                    "amendment chain too large, create a successor")
        event = dict(body, id=identity(body))
        self.replay(event)
        journal, view = self.journal(), self.render()
        require(os.path.samestat(os.fstat(self.fd), os.stat(self.job.project_dir,
                follow_symlinks=False)), "project moved")
        if len(journal) > files.MAX_FILE_BYTES and self.raw:
            require(len(self.pages) < 1023, "project archive limit")
            name = "decisions-" + digest(self.raw) + ".md"
            self.pages.insert(0, name)
            self.offset = len(self.events) - 1
            journal = self.journal()
            require(len(journal) <= files.MAX_FILE_BYTES, "proposal too large")
            put(self.fd, name, self.raw)
        require(len(journal) <= files.MAX_FILE_BYTES, "proposal too large")
        require(os.path.samestat(os.fstat(self.fd), os.stat(self.job.project_dir,
                follow_symlinks=False)), "project moved")
        put(self.fd, LOG, journal, self.raw)
        self.install_witness()
        put(self.fd, VIEW, view, self.view)
        require(os.path.samestat(os.fstat(self.fd), os.stat(self.job.project_dir,
                follow_symlinks=False)), "project moved during publication, reconcile both trees")
        self.raw, self.view = journal, view
        if event["result"] == "request":
            raise NeedsOwner("owner approval required " + event["id"])
        return event


@contextmanager
def register(job, recover=False, validate=False):
    fd = fsafe.open_beneath(job.projects_root, [job.project])
    try:
        try:
            timing.lock(fd)
        except BlockingIOError:
            raise Busy("project busy, retry the same command")
        # Validate immutable snapshots outside the lock, then check the exact
        # head before using them. Retry if another local writer won the race.
        for attempt in range(3):
            ledger = Register(job, fd, recover)
            fcntl.flock(fd, fcntl.LOCK_UN)
            try:
                ledger.check_records()
                if validate:
                    ledger.validate_sources()
            except HarnessError as error:
                failure = error
            else:
                failure = None
            try:
                timing.lock(fd)
            except BlockingIOError:
                raise Busy("project busy, retry the same command")
            if (ledger.raw, ledger.view, ledger.marker) == tuple(read(fd, k) for k in (LOG, VIEW, MARKER)):
                if failure:
                    raise failure
                if ledger.raw and ledger.config != owner_config(job):
                    continue
                require(os.path.samestat(os.fstat(fd), os.stat(job.project_dir, follow_symlinks=False)),
                        "project moved")
                yield ledger
                return
        raise Busy("project changed, retry the same command")
    except (KeyError, ValueError, IndexError, TypeError, AttributeError, RecursionError, OSError) as exc:
        raise HarnessError("invalid project input or history, check action fields and references: " + str(exc))
    finally:
        os.close(fd)


def verify_report(data, proposal):
    fields = frontmatter.parse_document(data)
    require(fields["status"] == "complete" and fields["verdict"] == "approve"
            and fields.get("verified", {}).get(proposal["id"]) == proposal["previous"],
            "missing independent verification")


def observe(job, p, reg):
    from .audit import Audit
    audit = Audit(job.path)
    audit.check()
    require(not audit.errors, "verification job failed audit")
    require(isinstance(p.get("review"), str) and p["review"].startswith("tasks/")
            and len(p["review"].split("/")) == 8, "expected a task review path")
    task = p["review"].split("/")[1]
    require(locations.TASK_ID.fullmatch(task) and task != "000-plan",
            "closure requires implementation review")
    record = audit.read("tasks/" + task + "/record.md")
    require(record and not any(ref.split("#")[-1][0] in "CH" for ref in record["carried_findings"]),
            "closure needs completed implementation without unresolved high or critical reports")
    rows = [r for r in audit.read("job.md")["tasks"] if r["id"] == task and r["status"] == "done"]
    require(len(rows) == 1, "closure requires a completed task")
    row = rows[0]
    candidates = [b for _, b, result in audit.inventory(task)
              if result == "succeeded" and b["run"] == "review" and b["output"] == p["review"]
              and (b["attempt"], b["round"]) == (row["attempt"], row["round"])]
    require(len(candidates) == 1, "expected the final successful review of the completed task")
    brief = candidates[0]
    data = audit.source(p["review"]).read_bytes()
    verify_report(data, p)
    require(covers(brief, p, reg),
            "verification outside reviewed scope")
    return dict(generation=brief["identity"], sha256=digest(data),
                brief_sha256=digest(source(job, p["review"][:-3] + ".brief.md")))


def capture(book, carried):
    from .evidence import findings
    tracked = findings(book.audit, book.inventory)
    ids = []
    with register(book.job, validate=True) as reg:
        require(book.chain == effective(reg, book.task), "effective contract changed")
        proposals = []
        edges = {}
        for edge in tracked["links"]:
            for end in ("left", "right"):
                edges.setdefault(edge[end], []).append(edge)
        pending = reg.pending.get(book.job.job_id)
        requested = {m["id"]: m for m in members(pending["proposal"])} if pending else {}
        reports = {}
        for ref in sorted(set(tracked["reports"]).intersection(carried)):
            path = ref.split("#")[0]
            token = book.complete[path[:-3] + ".brief.md"]["identity"]
            key = identity([reg.project, book.job.job_id, ref, token])
            ids.append(key)
            decision = book.snapshot.get(book.folder + "decision.md")
            if path not in reports:
                reports[path] = (digest(book.snapshot[path]),
                                 digest(source(book.job, path[:-3] + ".brief.md")))
            reg.locations[key] = ref
            links = edges.get(ref, [])
            # Preserve exact proposals across an upgrade during approval or publication.
            previous = reg.items.get(key) or requested.get(key)
            if previous and previous["links"] == tracked["links"]:
                links = previous["links"]
            proposal = dict(action="defer", task=book.task, id=key, ref=ref, generation=token,
                            sha256=reports[path][0], links=links, brief_sha256=reports[path][1],
                            reason="unresolved final finding",
                            decision_sha256=digest(decision) if decision else None)
            if key in reg.items:
                require(all(reg.items[key][k] == v for k, v in proposal.items()), "changed carry")
            else:
                proposals.append(proposal)
        if proposals:
            if len(proposals) > 1:
                proposals[0]["additional"] = proposals[1:]
            reg.submit(proposals[0])
        return ids, reg.summary()


def parser(commands):
    cmd = commands.add_parser("project", help="inspect or update project decisions and risks")
    cmd.add_argument("--job", required=True)
    cmd.add_argument("--data-root")
    cmd.add_argument("--at", help="read handoff at a recorded decision ID with --show")
    mode = cmd.add_mutually_exclusive_group(required=True)
    mode.add_argument("--show", action="store_true")
    mode.add_argument("--gate", metavar="MILESTONE")
    mode.add_argument("--apply", metavar="JSON")
    mode.add_argument("--recover", action="store_true")
    cmd.set_defaults(handler=run)


def halt_for_owner(job, detail):
    fd = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id])
    try:
        raw = read(fd, "job.md")
        state = frontmatter.parse_document(raw)
        if state.get("status") == "running":
            state.update(status="halted", halt=dict(reason="needs-human",
                         task=state.get("current_task"), detail=detail, superseded=[]))
            body = re.split(rb"(?m)^---[ \t]*\r?$", raw, maxsplit=2)[2].decode()
            put(fd, "job.md", document(state, body + "\n- " + detail + "\n"), raw)
    finally:
        os.close(fd)


def run(args, out):
    job = locations.locate_job(locations.data_root(args.data_root), args.job)
    writer = None
    try:
        if args.apply is not None:
            writer = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id, "tasks"])
            timing.lock(writer)
        with register(job, args.recover, validate=True) as reg:
            require(not args.at or args.show, "--at requires --show")
            if args.at:
                result = dict(handoff=reg.located(reg.at(args.at, job.job_id)))
            elif writer is not None:
                p = load(args.apply.encode())
                require(not re.search(r"[\ud800-\udfff]", encode(p)), "unpaired surrogate in proposal")
                require(isinstance(p, dict) and p.get("action") in
                        ("severity", "withdraw", "close", "reopen", "assign", "amend")
                        and "additional" not in p, "expected a supported project action")
                if p["action"] in ("assign", "severity", "close", "reopen"):
                    require(p.get("id") in reg.items, "unknown obligation ID")
                    require(p.get("previous") == reg.items[p["id"]]["revision"], "stale risk revision")
                if p["action"] == "close":
                    p["observation"] = observe(job, p, reg)
                if p["action"] == "amend":
                    prepare_amendment(job, p)
                try:
                    result = reg.submit(p)
                except NeedsOwner as exc:
                    halt_for_owner(job, str(exc))
                    raise
            elif args.gate is not None:
                require(locations.SLUG.fullmatch(args.gate), "invalid gate")
                challenged = {e["proposal"]["id"] for e in reg.pending.values()
                              if e["proposal"]["action"] == "reopen"}
                blockers = [k for k, item in reg.items.items() if (item["state"] != "closed" or k in challenged)
                            and args.gate in item["milestones"]]
                missing = unassigned(reg.items)
                require(not blockers, "blocked by " + encode(blockers) + ", unassigned " + encode(missing))
                result = dict(eligible=args.gate, unassigned=missing, head=reg.events[-1]["id"] if reg.events else None)
            else:
                rules = frontmatter.parse_document(read(reg.fd, "project.md")).get("authority", [])
                result = dict(authority=rules, authority_sha256=identity(rules),
                              obligations=reg.items, decisions=reg.events, pending=reg.pending,
                              handoff=reg.located(reg.relevant()), unassigned=unassigned(reg.items))
        print(encode(result), file=out)
    except OSError as error:
        raise HarnessError("project unavailable: " + error.strerror)
    finally:
        if writer is not None:
            os.close(writer)
    return 0


def pins(job, task):
    require(locations.TASK_ID.fullmatch(task) and task != "000-plan", "invalid amendment task")
    plan = source(job, "plan.md")
    contract = snapshots.contract(source(job, "tasks/" + task + "/task.md"))
    if not job.job_source("job.md").read_frontmatter().get("plan_imported"):
        draft = "tasks/000-plan/output/"
        require(plan == source(job, draft + "plan.md") and
                contract == snapshots.contract(source(job, draft + "tasks/" + task + ".md")),
                "amendment requires original published inputs")
    return dict(plan=digest(plan), contract=contract)


def prepare_amendment(job, proposal):
    state = job.job_source("job.md").read_frontmatter()
    rows = [r for r in state["tasks"] if r["id"] == proposal.get("task")]
    require(len(rows) == 1 and type(proposal.get("urgent")) is bool,
            "amend requires a job task and boolean urgent")
    row = rows[0]
    require(row["status"] == "pending" or (proposal["urgent"] is True and
            row["status"] == "running" and state["current_task"] == row["id"]),
            "amend pending tasks only or request urgent stop")
    require(not any(k in state for k in ("archiving", "resetting", "retrying")),
            "finish recovery before amending")
    from .audit import Audit
    audit = Audit(job.path)
    proposal["obsolete"] = [b["identity"] for _, b, result in audit.inventory(row["id"])
                            if result == "succeeded"]
    require(not audit.errors, "invalid amendment history")
    from .verification import validate
    config = job.project_source("project", "project.md").read_frontmatter()
    proposal["required"] = [c for c in validate(config.get("verification", [])) if c["required"]]
    proposal.update(pins(job, row["id"]))


def effective(reg, task):
    chain = reg.changes.get((reg.job.job_id, task), [])
    if chain:
        expected = pins(reg.job, task)
        require(all(all(p[k] == v for k, v in expected.items()) for p in chain),
                "original approved inputs changed")
    return chain


def confirm(chain, fields):
    require(fields.get("applied_amendments", []) == [a["id"] for a in chain],
            "wrong applied_amendments")
    if chain:
        passed = {c["command"] for c in checks(fields) if c["outcome"] == "passed"}
        require(all(set(a["rechecks"]) <= passed for a in chain), "missing amendment recheck")


def check_schedule(chain, schedule):
    start = max((i for i, change in enumerate(chain) if change.get("replace_checks")), default=0)
    require(all(check in schedule for change in chain[start:] for check in change["required"]),
            "amended task lost required verification")


def current(chain, brief):
    if brief.get("run") == "work" and brief.get("amendments", []) == chain:
        check_schedule(chain, brief.get("schedule", []))
    return (brief.get("amendments", []) == chain and
            all(brief.get("identity") not in a["obsolete"] for a in chain))


def dispatch(job, brief):
    with register(job) as reg:
        reg.check_handoff(brief)
        require(job.job_id not in reg.pending, "pending owner decision")
        require(current(effective(reg, brief.get("task")), brief),
                "superseded instructions")


def boundary(book):
    from . import lifecycle
    with register(book.job, validate=True) as reg:
        pending = reg.pending.get(book.job.job_id)
        if pending:
            if pending["proposal"]["action"] != "defer" or not approved(reg.config, pending["id"]):
                raise NeedsOwner("owner decision required " + pending["id"])
        book.chain = effective(reg, book.task)
        check_schedule(book.chain, book.schedule)
        book.risks = reg.summary()
        if "snapshot" in book.risks:
            book.pages = handoff_pages(reg.relevant(), book.risks["snapshot"])
            book.risks["pages"] = len(book.pages)
        for _, brief, result in book.inventory:
            if result == "succeeded":
                reg.check_handoff(brief)
    active = [(path, b) for path, b, result in book.inventory if result == "succeeded"]
    if all(current(book.chain, b) for _, b in active):
        return None
    require(book.chain and book.chain[-1]["urgent"], "wrong effective instructions")
    if not book.args.resume or not book.was_halted:
        book.state.update(status="halted", halt=dict(reason="needs-human", task=book.task,
                          detail="urgent amendment, drain all launches", superseded=[]))
        return book.save("halt for urgent amendment")
    raw, error = fsafe.read_at(book.fd, timing.FILE, timing.LIMIT)
    require(not error or error == "missing", "cannot verify timing")
    events = load(raw) if raw else []
    require(not timing.replay(events, book.job.project + "/" + book.job.job_id)["outstanding"],
            "reconcile outstanding timing runs")
    for path, b in active:
        if b["launch"] == "cli":
            status = lifecycle.report(os.path.join(book.job.path, path))
            require(status.state in ("succeeded", "not-started", "failed", "interrupted"),
                    "wait for CLI")
        elif not book.audit.read(b["output"], optional=True):
            require(b["identity"] in (book.args.interrupt or "").split(","),
                    "confirm stopped native identities with --interrupt")
    book.row.update(status="pending")
    return book.reset(book.task)


def inspect(job):
    from .audit import Audit
    with register(job, validate=True) as reg:
        audit = Audit(job.path)
        state = audit.read("job.md") or {}
        for row in state.get("tasks", []):
            task = row["id"]
            require(locations.TASK_ID.fullmatch(task), "invalid task")
            chain = effective(reg, task)
            for path, brief, result in audit.inventory(task):
                if result != "succeeded":
                    continue
                reg.check_handoff(brief)
                require(current(chain, brief), "stale effective instructions")
                if brief["run"] == "work" and brief.get("identity"):
                    report = audit.read(brief["output"], optional=True)
                    if report and report.get("status") == "complete":
                        confirm(chain, report)
            record = audit.read("tasks/" + task + "/record.md", optional=True)
            if record and "obligations" in record:
                from .evidence import findings
                inv = list(audit.inventory(task))
                tracked = findings(audit, inv)
                generations = {b["output"]: b["identity"] for _, b, result in inv
                               if result == "succeeded"}
                expected = [identity([reg.project, job.job_id, ref, generations[ref.split("#")[0]]])
                            for ref in sorted(set(tracked["reports"]).intersection(record["carried_findings"]))]
                require(expected == record["obligations"] and set(expected) <= reg.items.keys(),
                        "lost obligation")
        require(not audit.errors, ", ".join(audit.errors))
        return unassigned(reg.items)
