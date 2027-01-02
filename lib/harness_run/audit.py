"""Read-only consistency checks on one job snapshot."""
from collections import Counter
from datetime import datetime
import hashlib
import os
import re

from . import files, frontmatter, fsafe, locations, outputs
from .errors import HarnessError, show_path

BRIEF = re.compile(r"(.+)\.brief(?:\.(superseded-(?:interrupted|failed|halt)|incomplete)-.+)?\.md")
ARCHIVE = re.compile(r"\.(?:superseded-(?:failed|halt|interrupted)|incomplete)-[0-9]{8}-[0-9]{4,6}\.md$")
HEADING = re.compile(r"^### ([CHML]\d+) \[(critical|high|medium|low)\](?:\s|$)")


def finding_ids(text):
    """Count canonical headings in the body, outside comments and fenced examples."""
    ids = Counter()
    fence = None
    comment = False
    header = True
    for line in text.split("\n")[1:]:
        if header:
            header = line.rstrip(" \t\r") != "---"
            continue
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*[ \t\r]*", line):
                fence = None
            continue
        if not comment:
            opening = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if opening:
                fence = opening[1]
                continue
            heading = HEADING.match(line)
            if heading:
                ids[heading[1]] += 1 if heading[1][0] == heading[2][0].upper() else 2
        offset = 0
        while True:
            marker = "-->" if comment else "<!--"
            index = line.find(marker, offset)
            if index < 0:
                break
            offset = index + len(marker)
            comment = not comment
    return ids


class Audit:
    def __init__(self, root):
        self.root = root
        self.errors = []

    def issue(self, path, reason):
        self.errors.append(show_path(path) + ": " + reason)

    def source(self, path):
        return files.Source(show_path(path), self.root, path.split("/"))

    def read(self, path, optional=False):
        try:
            return self.source(path).read_frontmatter()
        except HarnessError as error:
            if not (optional and isinstance(error, files.MissingFile)):
                self.errors.append(str(error))
            return None

    def names(self, path, optional=False):
        try:
            fd = fsafe.open_beneath(self.root, path.split("/"))
            try:
                return sorted(os.listdir(fd))
            finally:
                os.close(fd)
        except OSError as error:
            if not (optional and isinstance(error, FileNotFoundError)):
                self.issue(path, error.strerror)
            return []

    def numbered(self, path, optional=False):
        numbers = [name for name in self.names(path, optional)
                   if locations.TWO_DIGITS.fullmatch(name)]
        for index, number in enumerate(numbers, 1):
            if int(number) != index:
                self.issue(path, "history gap, expected %02d before %s" % (index, number))
                break
        return numbers

    def usage_inventory(self, task):
        yield from self.inventory(task)
        for name in self.names("tasks/" + task, optional=True):
            if re.fullmatch(r"attempts.reset-\d{8}-\d{4,6}", name):
                yield from self.inventory(task, name)

    def inventory(self, task, attempts="attempts"):
        base = "tasks/" + task + "/" + attempts
        for attempt in self.numbered(base, optional=True):
            rounds = base + "/" + attempt + "/rounds"
            for number in self.numbered(rounds):
                folder = rounds + "/" + number
                for reviews in (False, True):
                    parent = folder + ("/reviews" if reviews else "")
                    names = set(self.names(parent, optional=reviews))
                    for name in sorted(names):
                        match = BRIEF.fullmatch(name)
                        if not match:
                            if (name.endswith(".md") and not ARCHIVE.search(name)
                                    and (reviews or name in ("work.md", "decision.md"))
                                    and name[:-3] + ".brief.md" not in names):
                                self.issue(parent + "/" + name, "output with no corresponding brief")
                            continue
                        path = parent + "/" + name
                        brief = self.read(path)
                        if brief is None:
                            continue
                        stem, result = match.groups()
                        kind = "review" if reviews else {"work": "work", "decision": "decide"}.get(stem)
                        if (not kind or brief.get("run") != kind or brief.get("task") != task
                                or str(brief.get("attempt")) not in (attempt, str(int(attempt)))
                                or str(brief.get("round")) not in (number, str(int(number)))
                                or (reviews and (brief.get("reviewer") != stem
                                                 or not locations.SLUG.fullmatch(stem)))):
                            self.issue(path, "brief disagrees with location")
                        started = brief.get("started")
                        try:
                            if not isinstance(started, str) or "T" not in started:
                                raise ValueError
                            datetime.fromisoformat(started)
                        except ValueError:
                            self.issue(path, "invalid started timestamp")
                        yield path, brief, result or "succeeded"

    def output(self, path, kind, pending):
        try:
            data = self.source(path).read_bytes()
        except HarnessError as error:
            if not (pending and isinstance(error, files.MissingFile)):
                self.errors.append(str(error))
            return None
        valid, reason = outputs.check_output(data, kind)
        if not valid:
            self.issue(path, reason)
            return None
        try:
            text = data.decode()
        except UnicodeError:
            self.issue(path, "invalid UTF-8")
            return None
        if "\x00" in text:
            self.issue(path, "NUL byte in output")
            return None
        fields = frontmatter.parse_document(data)
        if not pending and (fields.get("status") != "complete" or fields.get("decision") == "halt"):
            self.issue(path, "halting output recorded as succeeded")
        if kind == "review":
            fields["_ids"] = finding_ids(text)
            counts = fields.get("findings")
            if isinstance(counts, dict):
                actual = Counter(ident[0] for ident in fields["_ids"])
                for severity in ("critical", "high", "medium", "low"):
                    if counts.get(severity, 0) != actual[severity[0].upper()]:
                        self.issue(path, severity + " count disagrees with headings")
        return fields

    def evidence(self, row, expected):
        task = row["id"]
        current = (row.get("attempt"), row.get("round"))
        running = row.get("status") == "running"
        rounds = set()
        final = set()
        decision = {}
        for ref, (brief, result) in expected.items():
            parts = ref.split("/")
            step = int(parts[3]), int(parts[5])
            rounds.add(step)
            if result != "succeeded":
                continue
            path = ref[:-len(".brief.md")] + ".md"
            kind = brief.get("run")
            if brief.get("output", path) != path:
                self.issue(ref, "wrong output path")
            fields = self.output(path, kind, running and step == current)
            if fields is None or step != current:
                continue
            if kind == "review":
                if row.get("status") == "done" and fields.get("verdict") == "reject":
                    self.issue(path, "final reviewer rejection on done task")
                ids = fields["_ids"]
                for ident in ids:
                    if ids[ident] != 1:
                        self.issue(path, "duplicate or inconsistent heading " + show_path(ident))
                    else:
                        final.add(path + "#" + ident)
            elif kind == "decide" and fields.get("decision") == "proceed":
                decision = fields
        if not rounds:
            if not running or current != (1, 1):
                self.issue("tasks/" + task + "/attempts", "no run briefs found")
        elif max(rounds) != current and not (
                running and row.get("awaiting_work") is True and current in (
                    (max(rounds)[0], max(rounds)[1] + 1), (max(rounds)[0] + 1, 1))
                and any(b.get("identity") for b, _ in expected.values())):
            self.issue("tasks/" + task, "latest run disagrees with job.md attempt or round")
        for attempt, number in sorted(rounds):
            folder = "tasks/%s/attempts/%02d/rounds/%02d" % (task, attempt, number)
            work = folder + "/work.brief.md"
            if work not in expected and not (running and current == (attempt, number)):
                self.issue(work, "missing work brief")
        previous = (0, 0)
        for attempt, number in sorted(rounds):
            if (attempt, number) not in ((previous[0], previous[1] + 1), (previous[0] + 1, 1)):
                self.issue("tasks/" + task + "/attempts", "gap in run briefs")
            previous = attempt, number
        from .routing import dismissal_refs
        dismissed = dismissal_refs(decision, {ref for ref in final if ref.split("#")[1][0] in "CH"})
        if dismissed is None:
            self.issue("tasks/" + task, "invalid dismissal or missing counterevidence")
        else:
            final.difference_update(dismissed)
        if task == "000-plan" and row.get("status") == "done":
            for ref in sorted(final):
                if ref.split("#")[1][0] in "CH":
                    self.issue(ref, "open critical or high on completed plan")
        return final

    def history(self, path, expected, runs):
        if not isinstance(runs, list):
            self.issue(path, "expected runs list")
            runs = []
        last = ""
        for entry in runs:
            ref = entry.get("brief") if isinstance(entry, dict) else None
            if not isinstance(ref, str) or ref not in expected:
                self.issue(path, "unknown or duplicate brief " + show_path(ref))
                continue
            brief, result = expected.pop(ref)
            fields = {key: brief.get(key) for key in
                      ("reviewer", "provider", "model", "effort", "launch", "launch_reason")}
            fields.update(kind=brief.get("run"), result=result)
            if "identity" in brief:
                fields["identity"] = brief["identity"]
                if result == "succeeded":
                    try:
                        raw = self.source(ref[:-9] + ".md").read_bytes()
                        fields["sha256"] = hashlib.sha256(raw).hexdigest()
                        if brief["run"] == "work":
                            fields["checks"] = frontmatter.parse_document(raw).get("checks")
                            from .evidence import optional, load
                            log = optional(self.source(ref[:-len("work.brief.md")] + "verification.json"))
                            if "verification" in entry or brief.get("evidence_version") == 2:
                                fields["verification"] = load(log) if log else []
                    except HarnessError as error:
                        self.issue(path, str(error))
            for key, value in fields.items():
                if entry.get(key) != value:
                    self.issue(path, key + " mismatch for " + show_path(ref))
            started = brief.get("started")
            if not isinstance(started, str) or not started or started < last:
                self.issue(path, "missing or out-of-order start for " + show_path(ref))
            else:
                last = started
        for ref in expected:
            self.issue(path, "missing run " + show_path(ref))

    def check_task(self, row, job):
        task, state = row["id"], row.get("status")
        path = "tasks/" + task + "/record.md"
        if state not in ("running", "pending", "done", "rejected"):
            self.issue("job.md", task + " invalid status")
        if job.get("status") == "done" and state != "done":
            self.issue("job.md", task + " unfinished in done job")
        if state in ("running", "done", "rejected"):
            for field in ("attempt", "round"):
                if type(row.get(field)) is not int or row[field] < 1:
                    self.issue("job.md", task + " invalid " + field)
        terminal = state in ("done", "rejected")
        imported = task == "000-plan" and job.get("plan_imported") is True
        if imported and "attempts" in self.names("tasks/" + task, optional=True):
            self.issue("tasks/000-plan/attempts", "planning history conflicts with plan_imported")
            imported = False
        optional = (imported and state == "done") or (not terminal and job.get("status") != "done")
        record = self.read(path, optional=optional)
        if imported and record is None:
            return
        expected = {p: (b, result) for p, b, result in self.inventory(task)}
        from . import evidence
        if not self.errors:
            try:
                evidence.inspect_task(self, row, expected)
            except (HarnessError, KeyError, TypeError, ValueError, AttributeError) as error:
                self.issue(path, str(error))
        final = set()
        if terminal or state == "running" or expected:
            final = self.evidence(row, expected)
        if record is None:
            return
        if not terminal:
            self.issue(path, "record on unfinished task")
        for key, field in (("task", "id"), ("status", "status"),
                           ("attempts", "attempt"), ("rounds", "round")):
            if key not in record or record[key] != row.get(field):
                self.issue(path, key + " disagrees with job.md")
        if "contract_sha256" in record:
            from . import snapshots
            try:
                pins = snapshots.inputs(self, "tasks/" + task + "/")
                if any(record.get(k) != v for k, v in pins.items()):
                    self.issue(path, "approved inputs changed")
                if not all(b.get("identity") for b, _ in expected.values()):
                    self.issue(path, "missing brief identity")
            except (HarnessError, OSError, KeyError, ValueError, TypeError) as error:
                self.issue(path, str(error))
        if "runs" in record:
            self.history(path, expected, record["runs"])
        refs = record.get("carried_findings")
        if not isinstance(refs, list):
            self.issue(path, "expected carried_findings list")
            return
        for ref in refs:
            if not isinstance(ref, str) or ref not in final:
                self.issue(path, "broken finding citation " + show_path(ref))
        for ref in sorted(final.difference(x for x in refs if isinstance(x, str))):
            self.issue(path, "missing carried finding " + show_path(ref))

    def task_ids(self, path, fields):
        tasks = fields.get("tasks")
        if not isinstance(tasks, list) or (path == "job.md" and not tasks):
            self.issue(path, "expected tasks list")
            return {}
        result = {}
        for row in tasks:
            task = row.get("id") if isinstance(row, dict) else None
            if not isinstance(task, str) or not locations.TASK_ID.fullmatch(task) or task in result:
                self.issue(path, "invalid or duplicate task " + show_path(task))
            else:
                result[task] = row
        return result

    def check(self):
        job = self.read("job.md")
        rows = self.task_ids("job.md", job) if job is not None else {}
        disk = {name for name in self.names("tasks") if locations.TASK_ID.fullmatch(name)}
        published = bool(rows.keys() - {"000-plan"}) or (job or {}).get("status") == "done"
        plan = self.read("plan.md", optional=not published)
        if plan is not None:
            planned = self.task_ids("plan.md", plan)
            for task in sorted(planned.keys() - rows.keys()):
                self.issue("plan.md", task + " absent from job.md")
            for task in sorted(rows.keys() - planned.keys() - {"000-plan"}):
                self.issue("plan.md", "missing task " + task)
        for task in sorted(disk - rows.keys()):
            if task == "000-plan" and (job or {}).get("plan_imported") is True:
                if "attempts" in self.names("tasks/000-plan"):
                    self.issue("tasks/000-plan/attempts", "planning history conflicts with plan_imported")
            self.issue("tasks/" + task, "not listed in job.md")
            # Inspect independent records even when job.md cannot be parsed.
            path = "tasks/" + task + "/record.md"
            record = self.read(path, optional=True)
            if record is not None:
                self.check_task(dict(id=task, status=record.get("status"),
                                     attempt=record.get("attempts"), round=record.get("rounds")), {})
        if job is None:
            return
        status = job.get("status")
        if status not in ("running", "halted", "done", "abandoned"):
            self.issue("job.md", "invalid status")
        if "plan_imported" in job and type(job["plan_imported"]) is not bool:
            self.issue("job.md", "plan_imported must be boolean")
        halt = job.get("halt")
        if (halt is not None and not isinstance(halt, dict)) or (
                status != "abandoned" and (status == "halted") != isinstance(halt, dict)):
            self.issue("job.md", "halt details disagree with status")
        if "000-plan" not in rows and job.get("plan_imported") is not True:
            self.issue("tasks/000-plan/record.md", "plan absent without explicit import")
        running = []
        for task, row in rows.items():
            if task not in disk and not (task == "000-plan" and job.get("plan_imported") is True):
                self.issue("tasks/" + task, "missing task directory")
            if row.get("status") == "running":
                running.append(task)
            self.check_task(row, job)
        if "archiving" in job:
            self.issue("job.md", "unfinished supersession")
        from . import evidence, usage
        try:
            if not self.errors:
                active = [(p, b, r) for task in rows for p, b, r in self.inventory(task)]
                usage.reconcile(self, active, None, identities_only=True)
                tokens = {p: b.get("identity") for p, b, r in active if r == "succeeded"}
                if any(tokens.get(p) != token for p, token in job.get("prepared", {}).items()):
                    self.issue("job.md", "missing prepared launch")
            if evidence.optional(self.source("usage.json")) is not None and not self.errors:
                key = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(self.root))))
                key += "/" + os.path.basename(os.path.abspath(self.root))
                usage.reconcile(self, [i for task in rows for i in self.usage_inventory(task)], key)
        except (HarnessError, KeyError, TypeError, ValueError, AttributeError) as error:
            self.issue("usage.json", str(error))
        current = job.get("current_task")
        if current is not None and (not isinstance(current, str) or current not in rows):
            self.issue("job.md", "unknown current_task")
        if len(running) > 1 or (status in ("running", "done") and
                                running != ([] if current is None else [current])):
            self.issue("job.md", "current_task disagrees with running tasks")


def run(args, out):
    audit = Audit(args.job)
    audit.check()
    from . import project
    root = os.path.abspath(args.job)
    if os.path.basename(os.path.dirname(root)) == "jobs":
        try:
            job = locations.locate_job(os.path.abspath(os.path.join(root, "../../../..")), root)
            unassigned = project.inspect(job)
            if unassigned:
                from .evidence import encode
                print(encode(dict(unassigned=unassigned)), file=out)
        except (HarnessError, OSError) as exc:
            audit.issue("project", str(exc))
    for message in audit.errors:
        print(message, file=out)
    return int(bool(audit.errors))
