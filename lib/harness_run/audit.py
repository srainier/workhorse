"""Read-only consistency checks on one job snapshot."""
import os
import re

from . import files, fsafe, locations
from .errors import HarnessError, show_path

BRIEF = re.compile(r"(.+)\.brief(?:\.(superseded-(?:interrupted|failed|halt)|incomplete)-.+)?\.md")
CITATION = re.compile(
    r"tasks/([^/]+)/attempts/\d{2,}/rounds/\d{2,}/reviews/[\w-]+\.md#([CHML]\d+)"
)
HEADING = re.compile(r"^### ([CHML]\d+) \[(critical|high|medium|low)\](?:\s|$)")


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

    def inventory(self, task):
        base = "tasks/" + task + "/attempts"
        for attempt in self.names(base, optional=True):
            if not re.fullmatch(r"[0-9]{2}", attempt):
                continue
            rounds = base + "/" + attempt + "/rounds"
            for number in self.names(rounds):
                if not re.fullmatch(r"[0-9]{2}", number):
                    continue
                folder = rounds + "/" + number
                for reviews in (False, True):
                    parent = folder + ("/reviews" if reviews else "")
                    for name in self.names(parent, optional=reviews):
                        match = BRIEF.fullmatch(name)
                        if not match:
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
                                or (reviews and brief.get("reviewer") != stem)):
                            self.issue(path, "brief disagrees with location")
                        yield path, brief, result or "succeeded"

    def history(self, path, row, runs):
        task = row["id"]
        expected = {p: (b, result) for p, b, result in self.inventory(task)}
        rounds = [(int(ref.split("/")[3]), int(ref.split("/")[5])) for ref in expected]
        if not rounds:
            self.issue(path, "no run briefs found")
        elif max(rounds) != (row.get("attempt"), row.get("round")):
            self.issue(path, "latest run disagrees with job.md attempt or round")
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
            for key, value in fields.items():
                if entry.get(key) != value or (key != "reviewer" and key not in entry):
                    self.issue(path, key + " mismatch for " + show_path(ref))
            started = brief.get("started")
            if not isinstance(started, str) or not started or started < last:
                self.issue(path, "missing or out-of-order start for " + show_path(ref))
            else:
                last = started
        for ref in expected:
            self.issue(path, "missing run " + show_path(ref))

    def citation(self, task, ref):
        match = CITATION.fullmatch(ref) if isinstance(ref, str) else None
        if not match or match[1] != task:
            return False
        try:
            lines = self.source(ref.split("#")[0]).read_bytes().decode().splitlines()
        except (HarnessError, UnicodeError):
            return False
        # Ignore sample findings in fenced code and frontmatter.
        headings = []
        fence = None
        header = lines[:1] == ["---"]
        for line in lines[int(header):]:
            if header:
                header = line != "---"
            elif fence:
                if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                    fence = None
            elif opening := re.match(r"^ {0,3}(`{3,}|~{3,})", line):
                fence = opening[1]
            elif (heading := HEADING.match(line)) and heading[1] == match[2]:
                headings.append(heading)
        return len(headings) == 1 and headings[0][2][0].upper() == match[2][0]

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
        imported = task == "000-plan" and state == "done" and job.get("plan_imported") is True
        record = self.read(path, optional=imported or (not terminal and job.get("status") != "done"))
        if record is None:
            return
        if not terminal:
            self.issue(path, "record on unfinished task")
        for key, field in (("task", "id"), ("status", "status"),
                           ("attempts", "attempt"), ("rounds", "round")):
            if key not in record or record[key] != row.get(field):
                self.issue(path, key + " disagrees with job.md")
        self.history(path, row, record.get("runs"))
        refs = record.get("carried_findings")
        if not isinstance(refs, list):
            self.issue(path, "expected carried_findings list")
            return
        for ref in refs:
            if not self.citation(task, ref):
                self.issue(path, "broken finding citation " + show_path(ref))

    def check(self):
        job = self.read("job.md")
        if job is None:
            return
        status = job.get("status")
        if status not in ("running", "halted", "done", "abandoned"):
            self.issue("job.md", "invalid status")
        if "plan_imported" in job and type(job["plan_imported"]) is not bool:
            self.issue("job.md", "plan_imported must be boolean")
        if (status == "halted") != isinstance(job.get("halt"), dict) and status != "abandoned":
            self.issue("job.md", "halt details disagree with status")
        tasks = job.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            self.issue("job.md", "expected nonempty tasks list")
            return
        seen = set()
        running = []
        for row in tasks:
            task = row.get("id") if isinstance(row, dict) else None
            if not isinstance(task, str) or not locations.TASK_ID.fullmatch(task) or task in seen:
                self.issue("job.md", "invalid or duplicate task " + show_path(task))
                continue
            seen.add(task)
            if row.get("status") == "running":
                running.append(task)
            self.check_task(row, job)
        current = job.get("current_task")
        if "000-plan" not in seen and job.get("plan_imported") is not True:
            self.issue("tasks/000-plan/record.md", "plan absent without explicit import")
        if current is not None and (not isinstance(current, str) or current not in seen):
            self.issue("job.md", "unknown current_task")
        if len(running) > 1 or (status in ("running", "done") and
                                running != ([] if current is None else [current])):
            self.issue("job.md", "current_task disagrees with running tasks")


def run(args, out):
    audit = Audit(args.job)
    audit.check()
    for message in audit.errors:
        print(message, file=out)
    return int(bool(audit.errors))
