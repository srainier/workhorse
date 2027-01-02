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


def source(job, path):
    parts = path.split("/")
    fd = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id, *parts[:-1]])
    try:
        data = read(fd, parts[-1])
        require(data is not None, "missing project citation")
        return data
    finally:
        os.close(fd)


def read(fd, name):
    data, error = fsafe.read_at(fd, name, files.MAX_FILE_BYTES)
    require(error == "missing" or (not error and fsafe.lstat_at(fd, name).st_nlink == 1),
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
            require(set(p) == {"task", "action", "previous", "urgent", "reason", "supersedes",
                    "replacement", "rechecks", "plan", "contract", "obsolete", "required"} and type(p["urgent"]) is bool
                    and p["replacement"].strip() and p["supersedes"].strip()
                    and isinstance(p["rechecks"], list) and p["rechecks"]
                    and all(c.strip() for c in p["rechecks"]), "invalid amendment")
            chain = self.changes.get((job, task), [])
            require(p["previous"] == (chain[-1]["id"] if chain else None), "stale amendment")
        else:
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

    def relevant(self):
        return {k: v for k, v in self.items.items() if v["state"] != "closed"
                and (not v["jobs"] or self.job.job_id in v["jobs"] or v["job"] == self.job.job_id)}

    def validate_sources(self):
        from .audit import Audit, finding_ids
        for event in self.events:
            p = event["proposal"]
            if event["result"] == "request" or p["action"] not in ("defer", "close"):
                continue
            job = locations.Job(self.job.data_root, self.job.project, event["job"])
            locations.locate_job(job.data_root, job.path)
            audit = Audit(job.path)
            ref, _, heading = p.get("ref", p.get("review")).partition("#")
            task = ref.split("/")[1]
            require(locations.TASK_ID.fullmatch(task) and ref.startswith("tasks/" + task + "/attempts/"),
                    "bad source task")
            pin = p if heading else p["observation"]
            matches = [path for path, b, r in audit.usage_inventory(task)
                       if r == "succeeded" and b.get("identity") == pin["generation"]
                       and b["run"] == "review" and b["output"] == ref]
            require(len(matches) == 1 and not audit.errors, "lost review generation")
            data = source(job, matches[0][:-9] + ".md")
            require(digest(source(job, matches[0])) == pin["brief_sha256"], "changed review brief")
            require(digest(data) == pin["sha256"], "changed review")
            if heading:
                if p["decision_sha256"]:
                    decision = matches[0].rsplit("/", 2)[0] + "/decision.md"
                    require(digest(source(job, decision)) == p["decision_sha256"],
                            "changed disposition evidence")
                require(finding_ids(data.decode())[heading] == 1, "lost heading")
            else:
                verify_report(data, p)
                brief = frontmatter.parse_document(source(job, matches[0]))
                require(brief["obligations"][p["id"]]["revision"] == p["previous"],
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
                        for key in record.get("obligations", []):
                            item = self.items[key]
                            require(item["job"] == name and item["task"] == task
                                    and item["ref"] in record["carried_findings"],
                                    "register disagrees with source record")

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
            if event is data["events"][-1] and self.events:
                previous = self.render()
            self.replay(event)
        require(self.raw == self.journal(), "invalid decision history")
        if self.view != self.render():
            require(recover and self.view == previous, "unfinished project transition, check --recover")
            self.validate_sources()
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
            allowed = delegated(body["rules"], scope) and body["pin"] == identity(body["rules"])
            if pending:
                require(result == "owner" and body["approval"] == pending["id"]
                        and p == pending["proposal"] and body["rules"] == pending["rules"]
                        and body["pin"] == pending["pin"],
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
        rules = frontmatter.parse_document(read(self.fd, "project.md")).get("authority", [])
        config = owner_config(self.job)
        pin = config.get("authority_pins", {}).get(self.job.project)
        pending = self.pending.get(job)
        body = dict(project=self.project, parent=self.events[-1]["id"] if self.events else None,
                    job=job, proposal=proposal, rules=rules, pin=pin)
        if proposal["action"] == "withdraw":
            body.update(result="withdraw")
        elif pending:
            require(pending["proposal"] == proposal and rules == pending["rules"],
                    "withdraw stale request " + pending["id"])
            require(config.get("owner_approval") == pending["id"],
                    "owner approval required " + pending["id"])
            body.update(result="owner", approval=pending["id"])
        else:
            allowed = delegated(rules, self.scope(job, proposal)) and pin == identity(rules)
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
    except (KeyError, ValueError, IndexError, TypeError, AttributeError, RecursionError, OSError) as exc:
        raise HarnessError("invalid project evidence: " + str(exc))
    finally:
        os.close(fd)


def verify_report(data, proposal):
    fields = frontmatter.parse_document(data)
    require(fields["status"] == "complete" and fields["verdict"] == "approve"
            and fields.get("verified", {}).get(proposal["id"]) == proposal["previous"],
            "missing independent verification")


def observe(job, p):
    from .audit import Audit
    audit = Audit(job.path)
    audit.check()
    require(not audit.errors, "verification job failed audit")
    task = p["review"].split("/")[1]
    require(locations.TASK_ID.fullmatch(task), "invalid task")
    row, = [r for r in audit.read("job.md")["tasks"] if r["id"] == task and r["status"] == "done"]
    brief, = [b for _, b, result in audit.inventory(task)
              if result == "succeeded" and b["run"] == "review" and b["output"] == p["review"]
              and (b["attempt"], b["round"]) == (row["attempt"], row["round"])]
    data = audit.source(p["review"]).read_bytes()
    verify_report(data, p)
    require(brief.get("obligations", {}).get(p["id"], {}).get("revision") == p["previous"],
            "verification outside reviewed scope")
    return dict(generation=brief["identity"], sha256=digest(data),
                brief_sha256=digest(source(job, p["review"][:-3] + ".brief.md")))


def capture(book, carried):
    from .evidence import findings
    tracked = findings(book.audit, book.inventory)
    ids = []
    with register(book.job) as reg:
        reg.validate_sources()
        require(book.chain == effective(reg, book.task), "effective contract changed")
        for ref in sorted(set(tracked["reports"]).intersection(carried)):
            path = ref.split("#")[0]
            token = book.complete[path[:-3] + ".brief.md"]["identity"]
            key = identity([reg.project, book.job.job_id, ref, token])
            ids.append(key)
            decision = book.snapshot.get(book.folder + "decision.md")
            proposal = dict(action="defer", task=book.task, id=key, ref=ref, generation=token,
                            sha256=digest(book.snapshot[path]), links=tracked["links"],
                            brief_sha256=digest(source(book.job, path[:-3] + ".brief.md")),
                            reason="unresolved final finding",
                            decision_sha256=digest(decision) if decision else None,
                            decision=frontmatter.parse_document(decision) if decision else None)
            if key in reg.items:
                require(all(reg.items[key][k] == v for k, v in proposal.items()), "changed carry")
            else:
                reg.submit(proposal)
        return ids, reg.relevant()


def parser(commands):
    cmd = commands.add_parser("project", help="inspect or update project decisions and risks")
    cmd.add_argument("--job", required=True)
    cmd.add_argument("--data-root")
    mode = cmd.add_mutually_exclusive_group(required=True)
    mode.add_argument("--show", action="store_true")
    mode.add_argument("--gate", metavar="MILESTONE")
    mode.add_argument("--apply", metavar="JSON")
    mode.add_argument("--recover", action="store_true")
    cmd.set_defaults(handler=run)


def run(args, out):
    job = locations.locate_job(locations.data_root(args.data_root), args.job)
    writer = None
    try:
        if args.apply is not None:
            writer = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id, "tasks"])
            timing.lock(writer)
        with register(job, args.recover) as reg:
            reg.validate_sources()
            if writer is not None:
                p = load(args.apply.encode())
                require(p["action"] != "defer", "book owns finding registration")
                if p["action"] == "close":
                    p["observation"] = observe(job, p)
                if p["action"] == "amend":
                    prepare_amendment(job, p)
                result = reg.submit(p)
            elif args.gate is not None:
                require(locations.SLUG.fullmatch(args.gate), "invalid gate")
                reg.check_records()
                blockers = [k for k, item in reg.items.items() if item["state"] != "closed"
                            and args.gate in item["milestones"]]
                require(not blockers, "blocked by " + encode(blockers))
                result = dict(eligible=args.gate, head=reg.events[-1]["id"] if reg.events else None)
            else:
                rules = frontmatter.parse_document(read(reg.fd, "project.md")).get("authority", [])
                result = dict(authority=rules, authority_sha256=identity(rules),
                              obligations=reg.items, decisions=reg.events, pending=reg.pending,
                              handoff=reg.relevant(), unassigned=[k for k, v in reg.items.items()
                              if v["state"] != "closed" and (not v["jobs"] or not v["owner"])])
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
    row, = [r for r in state["tasks"] if r["id"] == proposal["task"]]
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
    require(all(check in schedule for change in chain for check in change["required"]),
            "amended task lost required verification")


def current(chain, brief):
    if brief.get("run") == "work" and brief.get("amendments", []) == chain:
        check_schedule(chain, brief.get("schedule", []))
    return (brief.get("amendments", []) == chain and
            all(brief.get("identity") not in a["obsolete"] for a in chain))


def dispatch(job, brief):
    with register(job) as reg:
        require(job.job_id not in reg.pending, "pending owner decision")
        require(current(effective(reg, brief.get("task")), brief),
                "superseded instructions")


def boundary(book):
    from . import lifecycle
    with register(book.job) as reg:
        pending = reg.pending.get(book.job.job_id)
        if pending:
            require(pending["proposal"]["action"] == "defer"
                    and owner_config(book.job).get("owner_approval") == pending["id"],
                    "owner decision required " + pending["id"])
        book.chain = effective(reg, book.task)
        check_schedule(book.chain, book.schedule)
        book.risks = reg.relevant()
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
    with register(job) as reg:
        reg.validate_sources()
        audit = Audit(job.path)
        state = audit.read("job.md") or {}
        for row in state.get("tasks", []):
            task = row["id"]
            require(locations.TASK_ID.fullmatch(task), "invalid task")
            chain = effective(reg, task)
            for path, brief, result in audit.inventory(task):
                if result != "succeeded":
                    continue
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
        return [k for k, item in reg.items.items() if item["state"] != "closed"
                and (not item["owner"] or not item["jobs"])]
