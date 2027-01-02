"""One mechanical step per call. No launch, Git or owner authority."""
from datetime import datetime
import hashlib
import os
import re
import secrets
from types import SimpleNamespace

from . import files, frontmatter, fsafe, lifecycle, locations, outputs, resolve, routing, timing
from . import usage, verification, snapshots, project
from .audit import Audit
from .errors import HarnessError
from .evidence import (InvalidReport, directory, document, encode, findings, inspect_task,
                       load, optional, put, require)


def register(commands):
    for name, help_text in (("book", "prepare or advance one task step"),
                            ("findings", "read qualified findings"),
                            ("import-usage", "merge normalized native usage")):
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument("--job", required=True)
        parser.add_argument("--data-root")
        if name == "book":
            parser.add_argument("--orchestrator", choices=("claude", "codex"), required=True)
            parser.add_argument("--interrupt", metavar="IDENTITY")
            parser.add_argument("--no-native-effort", action="flag")
            parser.add_argument("--resume", action="flag")
            parser.add_argument("--ambiguous", action="flag")
        else:
            parser.add_argument("--task" if name == "findings" else "--source", required=True)
        parser.set_defaults(handler=run)


def run(args, out):
    job = locations.locate_job(locations.data_root(args.data_root), args.job)
    audit = Audit(job.path)
    if args.command == "findings":
        require(locations.TASK_ID.fullmatch(args.task), "invalid task")
        result = findings(audit, list(audit.inventory(args.task)))
        result["archives"] = {}
        for name in audit.names("tasks/" + args.task):
            if re.fullmatch(r"attempts.reset-\d{8}-\d{4,6}", name):
                result["archives"][name] = findings(audit, list(audit.inventory(args.task, name)),
                                                    archived=True)
    else:
        fd = fsafe.open_beneath(job.projects_root, [job.project, "jobs", job.job_id])
        writer = None
        try:
            writer = os.open("tasks", fsafe.DIR_FLAGS, dir_fd=fd)
            timing.lock(writer)
            raw = audit.source("job.md").read_bytes()
            state = frontmatter.parse_document(raw)
            rows = audit.task_ids("job.md", state)
            require(not audit.errors, "invalid job rows")
            if args.command == "import-usage":
                inventory = [item for task in rows for item in audit.usage_inventory(task)]
                result = usage.reconcile(audit, inventory, job, fd, args.source)
            else:
                result = Book(job, audit, args, fd, raw, state, rows).advance()
        except (ValueError, TypeError, KeyError, AttributeError, IndexError) as error:
            raise HarnessError("invalid bookkeeping input: " + str(error))
        except OSError as error:
            raise HarnessError("bookkeeping unavailable: " + error.strerror)
        finally:
            if writer is not None:
                os.close(writer)
            os.close(fd)
    print(encode(result), file=out)
    return 0


def now():
    return datetime.now().isoformat(timespec="seconds")


def archive(fd, entry):
    path, suffix = entry
    match = timing.BRIEF.fullmatch(path)
    require(match and locations.TASK_ID.fullmatch(match[1]) and
            (not match[2] or locations.SLUG.fullmatch(match[2])) and
            re.fullmatch(r"\.superseded-(failed|halt|interrupted)-\d{8}-\d{6}", suffix),
            "invalid recovery intent")
    folder, stem = path[:-9].rsplit("/", 1)
    with directory(fd, folder) as parent:
        for src, dst in ((stem + ".md", stem + suffix + ".md"),
                         (stem + ".cli", stem + ".cli" + suffix),
                         (stem + ".brief.md", stem + ".brief" + suffix + ".md")):
            if fsafe.lstat_at(parent, src):
                require(not fsafe.lstat_at(parent, dst), "archive conflict")
                os.rename(src, dst, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
        require(fsafe.lstat_at(parent, dst), "missing archived brief")


class Book:
    def __init__(self, job, audit, args, fd, raw, state, rows):
        self.job, self.audit, self.args, self.fd = job, audit, args, fd
        self.raw, self.state, self.rows = raw, state, rows
        self.was_halted = state.get("status") == "halted"
        self.read = audit.source
        self.project = job.project_source("project", "project.md").read_frontmatter()

    def save(self, action):
        stamp = now()
        self.state.update(updated=stamp)
        body = re.split(rb"(?m)^---[ \t]*\r?$", self.raw, maxsplit=2)[2].decode()
        body = body.rstrip() + "\n- " + stamp + " " + action + "\n"
        raw = document(self.state, body)
        put(self.fd, "job.md", raw, self.raw)
        self.raw = raw
        return action

    def recover(self):
        for entry in self.state["archiving"]:
            archive(self.fd, entry)
        del self.state["archiving"]
        self.state.pop("prepared", None)
        return self.save("archived " + self.state["current_task"])

    def stop(self, failures):
        entries = []
        order = ["work"] + ["reviews/" + r["name"] for r in self.roles] + ["decision"]
        halting = [(path, cause, reason) for path, cause, reason in failures
                   if cause != "interrupted" or any(
                       p.startswith(path[:-3] + ".superseded-interrupted-")
                       for p, _, _ in self.inventory)]
        halt = bool(halting)
        failures = sorted(halting or failures, key=lambda x: (
            ("failed", "halt", "interrupted").index(x[1]), order.index(x[0][len(self.folder):-9])))
        stamp = datetime.now().strftime("-%Y%m%d-%H%M%S")
        for path, cause, reason in failures:
            suffix = ".superseded-" + cause + stamp
            require(not any(p == path[:-3] + suffix + ".md" for p, _, _ in self.inventory),
                    "supersession timestamp occupied, retry in one second")
            entries.append([path, suffix])
        self.state["archiving"] = entries
        if halt:
            refs = [p[:-3] + s + ".md" for p, s in entries]
            path, cause, reason = failures[0]
            detail = refs[0]
            extra = {}
            if cause == "failed":
                brief = self.read(path).read_frontmatter()
                extra.update(provider=brief["provider"], category="invalid-output", log=None)
                if brief["launch"] == "cli":
                    report = lifecycle.report(os.path.join(self.job.path, path))
                    folder = path[:-9] + ".cli" + entries[0][1] + "/"
                    detail = folder + "status.json"
                    extra.update(category=report.category or "crash",
                                 log=folder + "events.jsonl" if report.log else None)
            elif cause == "halt":
                detail = path[:-9] + entries[0][1] + ".md"
            self.state.update(status="halted", halt=dict(task=self.task, superseded=refs,
                              detail=detail, reason=reason, **extra))
        self.save("archiving " + encode(entries))
        return self.recover()

    def select(self):
        running = [t for t, r in self.rows.items() if r["status"] == "running"]
        current = self.state.get("current_task")
        require(running == ([current] if current else []), "inconsistent current task")
        if current:
            return current
        done = {t for t, r in self.rows.items() if r["status"] == "done"}
        if done == self.rows.keys():
            self.state.update(status="done")
            return None
        for task, row in self.rows.items():
            if row["status"] == "pending" and set(self.read("tasks/" + task +
                    "/task.md").read_frontmatter().get("depends_on", [])) <= done:
                require(not list(self.audit.inventory(task)) and not self.audit.errors,
                        "archive previous attempts before reset")
                self.state.update(current_task=task)
                row.update(status="running", attempt=1, round=1)
                self.save("start " + task)
                return task
        raise HarnessError("no ready task")

    def limit(self, name, default):
        config = resolve._read_config(self.job.data_root)
        for fields in (self.contract if name == "max_rounds" else {},
                       self.project.get("defaults", {}), config.get("defaults", {})):
            if name in fields:
                n = fields[name]
                require(type(n) is int and 1 <= n <= 99, "invalid " + name)
                return n
        return default

    def prepare(self, kind, role=None):
        name = role["name"] if role else None
        stem = "reviews/" + name if role else "decision" if kind == "decide" else "work"
        path = self.folder + stem + ".brief.md"
        work = os.path.join(self.job.path, self.folder + "work.brief.md") if role else None
        settings = resolve.resolve_run(resolve.Request(self.job.path, self.task, kind,
            self.args.orchestrator, name, work, not self.args.no_native_effort, self.job.data_root))
        old = self.audit.read(path, optional=True)
        fields = {k: getattr(settings, k) for k in resolve.OUTPUT_FIELDS}
        mode = "return" if kind != "work" and settings.launch == "cli" else "write"
        fields.update(run=kind, job=self.job.job_id, task=self.task, attempt=self.row["attempt"],
                      round=self.row["round"], reviewer=name, output=self.folder + stem + ".md",
                      output_mode=mode, started=old["started"] if old else now(),
                      identity=old["identity"] if old else secrets.token_hex(16))
        lines = ["Read harness:docs/runs.md, type_file and " + self.base + "task.md.",
                 "Follow output_mode. Write output last or return only the complete document.",
                 "Read task Answers. Reconcile surviving changes from superseded runs."]
        risks = old.get("obligations") if old else self.risks
        if risks:
            fields["obligations"] = risks
            if "pages" in risks:
                if not old:
                    self.staged.update(self.pages)
                lines.append("Read handoffs/" + risks["snapshot"] + "/1.json through "
                             + str(risks["pages"]) + ".json. Match original reports by generation."
                             " Address listed obligations and preserve citations in planning and handoff.")
            else:
                lines.append("For a snapshot read project --show --at HEAD using the snapshot ID. Address listed obligations and preserve citations in planning and handoff.")
        if self.chain:
            fields["amendments"] = self.chain
            lines.append("Apply amendments in order. Confirm applied_amendments and all rechecks.")
        if self.task == "000-plan":
            instructions = files.Source("orchestrator", path=os.path.join(
                locations.HARNESS_REPO, "orchestrator.md")).read_bytes().decode()
            lines.append(instructions.split("### Planning checks\n")[1].split("\n## ")[0])
        if kind != "work":
            fields.update(self.pins)
            fields["work_sha256"] = hashlib.sha256(self.read(self.folder + "work.md").read_bytes()).hexdigest()
        if kind == "work":
            fields.update(roster=self.roles, schedule=self.schedule, evidence_version=2)
            if self.row["round"] > 1:
                last = self.folder[:-3] + "%02d/verification.json" % (self.row["round"] - 1)
                if optional(self.read(last)) is not None:
                    lines.append("Recheck and address verification evidence in " + last)
            lines.append("Include checks per spec §19. On retry undo previous changes using only "
                         "workspace_changes from old work. Never read rejected output.")
        else:
            lines.append("Inspect " + self.folder + "work.md and applicable verification.json.")
        if role:
            fields["focus"] = role["focus"]
            lines.append("Focus: " + role["focus"] + ". Check changes, earlier findings and "
                         "previously clean controls. Broaden beyond the diff for changed boundaries, "
                         "interfaces, schemas, units, dependencies, ownership, security or configuration. "
                         "Never inspect peer reviews this round or any aggregate of them. "
                         "Give each of your prior open findings a resolved or continued entry.")
        if kind == "decide":
            fields["ambiguous"] = bool(self.args.ambiguous)
            fields["review_sha256"] = self.review_hashes()
            lines.append("Apply §14 version 2 individual rulings and recurrence. Rounds left: "
                         + str(max(0, self.maximum - self.row["round"])))
            for task, row in self.rows.items():
                if row["status"] == "done":
                    record = self.audit.read("tasks/" + task + "/record.md", optional=True)
                    lines.append("Carried: " + encode((record or {}).get("carried_findings", [])))
        for ref, prior, result in self.inventory:
            if result != "succeeded":
                if ref.startswith(path[:-3] + "."):
                    archived = ref.replace(".brief.", ".")
                    lines.append("Output if present: " + archived)
                    lines.append("Superseded: " + ref + " " + result)
            elif (not ref.startswith(self.folder) or kind == "decide") and (
                    prior["run"] == "decide" and not ref.startswith(self.folder) or
                    prior["run"] == "review" and (not role or prior["reviewer"] == name)):
                lines.append("Read " + ref[:-9] + ".md")
        require(not self.audit.errors, "invalid brief history")
        self.staged[path] = document(fields, "\n".join(lines) + "\n")
        return path

    def review_hashes(self):
        return {role["name"]: hashlib.sha256(self.read(self.folder + "reviews/" +
                role["name"] + ".md").read_bytes()).hexdigest() for role in self.roles}

    def classify(self):
        pending, failures = [], []
        self.snapshot = {}
        self.pins = None
        native_pending = False
        anomaly = False
        self.running = False
        self.complete = {}
        for path, brief, result in self.inventory:
            if result != "succeeded" or not path.startswith(self.folder):
                continue
            require(brief.get("output") == path[:-9] + ".md" and brief.get("identity")
                    and brief.get("job") == self.job.job_id, "reconcile legacy or unrelated brief")
            if brief["launch"] == "cli":
                report = lifecycle.report(os.path.join(self.job.path, path))
                if report.state in ("running", "not-started"):
                    self.running |= report.state == "running"
                    pending.append(path)
                    continue
                if report.state in ("failed", "interrupted"):
                    failures.append((path, report.state, "error"))
                    continue
                if report.state != "succeeded":
                    anomaly = True
                    continue
            else:
                require(brief["launch"] == "native", "unknown launch")
            data = optional(self.read(brief["output"]))
            if data is None:
                if brief["identity"] in (self.args.interrupt or "").split(",") and brief["launch"] == "native":
                    failures.append((path, "interrupted", "error"))
                else:
                    native_pending = True
                    pending.append(path)
                continue
            if not outputs.check_output(data, brief["run"], identified=True)[0]:
                try:
                    interrupted = "status" not in frontmatter.parse_document(data)
                except HarnessError:
                    interrupted = True
                failures.append((path, "interrupted" if interrupted else "failed", "error"))
                continue
            self.snapshot[brief["output"]] = data
            fields = frontmatter.parse_document(data)
            if brief["run"] == "work" and fields["status"] == "complete":
                try:
                    project.confirm(self.chain, fields)
                except HarnessError:
                    failures.append((path, "failed", "error"))
                    continue
            if fields["status"] == "halt":
                failures.append((path, "halt", fields["halt_reason"]))
            else:
                self.complete[path] = brief
        if self.running or (native_pending and (failures or anomaly)):
            return "wait"
        require(not anomaly, "CLI anomaly")
        if failures:
            return self.stop(failures)
        return pending

    def group(self, paths):
        # Persist the launch set only once. Individual brief files can precede
        # this update if preparation stopped halfway through the roster.
        self.unchanged()
        for path, data in self.staged.items():
            if path.startswith("handoffs/"):
                put(self.fd, path, data)
        for path in paths:
            put(self.fd, path, self.staged[path])
        group = {p: self.read(p).read_frontmatter()["identity"] for p in paths}
        self.row.pop("awaiting_work", None)
        if self.state.get("prepared") != group:
            self.state.update(prepared=group)
            self.save("prepared " + " ".join(paths))
        return paths

    def unchanged(self):
        require(self.read("job.md").read_bytes() == self.raw and
                self.read(self.base + "task.md").read_bytes() == self.contract_raw and
                self.job.project_source("project", "project.md").read_frontmatter() == self.project
                and list(self.audit.inventory(self.task)) == self.inventory and
                all(self.read(p).read_bytes() == raw for p, raw in self.snapshot.items())
                and (self.pins is None or self.pins == snapshots.inputs(self.audit, self.base))
                and not self.audit.errors, "inputs changed")

    def resume(self):
        old = self.state.get("halt") or {}
        rejected = next((k for k, r in self.rows.items() if r["status"] == "rejected"), None)
        if rejected:
            self.state.update(status="halted", halt=old or dict(task=rejected, reason="blocked",
                              detail="tasks/" + rejected + "/record.md", superseded=[]))
            return self.save("still rejected " + rejected)
        self.state.update(status="running", halt=None)
        self.save("owner resume " + encode(old))

    def reset(self, task):
        stamp = self.state.get("resetting", {}).get("time")
        if not stamp:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            self.state["resetting"] = dict(task=task, time=stamp)
            self.save("resetting " + task)
        require(re.fullmatch(r"[0-9]{8}-[0-9]{6}", stamp), "invalid reset time")
        with directory(self.fd, "tasks/" + task) as parent:
            for name in ("attempts", "output", "record.md"):
                dst = name.split(".")[0] + ".reset-" + stamp + (".md" if name == "record.md" else "")
                if fsafe.lstat_at(parent, name):
                    require(not fsafe.lstat_at(parent, dst), "reset archive conflict")
                    os.rename(name, dst, src_dir_fd=parent, dst_dir_fd=parent)
                    os.fsync(parent)
        del self.state["resetting"]
        if self.state.get("current_task") == task:
            self.state.update(current_task=None)
            self.state.pop("prepared", None)
        self.rows[task].pop("verification_revisions", None)
        return self.save("reset " + task)

    def retry(self):
        a = self.row["attempt"]
        require(self.state["retrying"] == [self.task, a, self.row["round"]], "stale retry")
        with directory(self.fd, self.base.rstrip("/")) as src, directory(
                self.fd, self.base + "attempts/%02d" % a) as dst:
            if fsafe.lstat_at(src, "output"):
                require(not fsafe.lstat_at(dst, "rejected-output"), "retry conflict")
                os.rename("output", "rejected-output", src_dir_fd=src, dst_dir_fd=dst)
                os.fsync(dst)
                os.fsync(src)
        del self.state["retrying"]
        self.row.update(attempt=a + 1, round=1, awaiting_work=True)
        return self.save("retry " + self.task)

    def advance(self):
        self.staged = {}
        self.running = False
        try:
            return self.step()
        except project.Busy:
            raise
        except verification.Outstanding as error:
            self.unchanged()
            self.state.pop("prepared", None)
            if self.row["round"] < self.maximum:
                if self.phase == "review" and not any(
                        b["run"] == "review" for b in self.complete.values()):
                    self.row.setdefault("verification_revisions", []).append(self.folder)
                self.row["round"] += 1
                self.row["awaiting_work"] = True
                return self.save("revise " + self.task + " " + str(error))
            self.state.update(status="halted", halt=dict(task=self.task, reason="blocked",
                              detail=self.folder + "verification.json", superseded=[]))
            return self.save("halt " + str(error))
        except (HarnessError, KeyError, IndexError, ValueError, TypeError, AttributeError, OSError) as error:
            # Never publish a partly mutated in-memory transition on an error.
            state = frontmatter.parse_document(self.raw)
            if (not self.running and state.get("status") == "running" and
                    not any(k in state for k in ("archiving", "retrying", "resetting"))):
                from .errors import show_path
                self.state = state
                state.update(status="halted", halt=dict(task=state.get("current_task"),
                             reason="needs-human" if isinstance(error, project.NeedsOwner) else "error", detail=show_path(error), superseded=[]))
                self.save("error halt")
            raise

    def restore_plan(self):
        # Re-enter the normal routing path. Keep a premature record even
        # if the current limit no longer authorizes the recorded decision.
        row = self.rows["000-plan"]
        records = "tasks/000-plan"
        inventory = list(self.audit.inventory("000-plan"))
        require(inventory and all(b.get("identity") for _, b, _ in inventory)
                and not self.audit.errors, "legacy publication needs §14 recovery")
        with directory(self.fd, records) as parent:
            if fsafe.lstat_at(parent, "record.md"):
                record = self.read(records + "/record.md").read_frontmatter()
                require(record.get("task") == "000-plan" and record.get("status") == "done"
                        and record.get("attempts") == row["attempt"]
                        and record.get("rounds") == row["round"], "conflicting plan record")
                name = datetime.now().strftime("record.unpublished-%Y%m%d-%H%M%S.md")
                require(not fsafe.lstat_at(parent, name), "publication archive conflict")
                os.rename("record.md", name, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
            else:
                require(any(re.fullmatch(r"record\.unpublished-[0-9]{8}-[0-9]{6}\.md", name)
                            for name in os.listdir(parent)), "missing recorded plan")
        self.state.update(current_task="000-plan", status="running", halt=None)
        row.update(status="running")
        return self.save("restored 000-plan for publication recheck")

    def step(self):
        if "archiving" in self.state:
            require(self.state.get("current_task") in self.rows and all(
                entry[0].startswith("tasks/" + self.state["current_task"] + "/attempts/")
                for entry in self.state["archiving"]), "wrong recovery task")
            return self.recover()
        require(self.state.get("id", self.job.job_id) == self.job.job_id and
                self.state.get("project", self.job.project) == self.job.project, "wrong job")
        if (self.args.resume and self.state["status"] == "halted" or
                self.state["status"] == "running" and self.state.get("halt")):
            result = self.resume()
            if result:
                return result
        if (list(self.rows) == ["000-plan"] and self.rows["000-plan"]["status"] == "done"
                and self.state["status"] in ("running", "done")):
            return self.restore_plan()
        if self.state["status"] != "running":
            return self.state["status"]
        if "resetting" in self.state:
            task = self.state["resetting"]["task"]
            require(task in self.rows and self.rows[task]["status"] == "pending", "stale reset")
            return self.reset(task)
        for task, row in self.rows.items():
            if row["status"] == "pending" and "attempts" in self.audit.names("tasks/" + task):
                return self.reset(task)
        self.task = self.select()
        if not self.task:
            return self.save("done")
        self.row = self.rows[self.task]
        a, n = self.row["attempt"], self.row["round"]
        require(all(type(i) is int and 1 <= i <= 99 for i in (a, n)), "invalid round")
        self.base = "tasks/" + self.task + "/"
        self.folder = self.base + "attempts/%02d/rounds/%02d/" % (a, n)
        if "retrying" in self.state:
            return self.retry()
        self.contract_raw = self.read(self.base + "task.md").read_bytes()
        self.contract = frontmatter.parse_document(self.contract_raw)
        self.roles = self.contract.get("reviewers", [])
        names = [role["name"] for role in self.roles]
        require(self.contract["id"] == self.task and len(set(names)) == len(names)
                and all(locations.reviewer_name(name) for name in names)
                and (names or self.task != "000-plan"), "invalid roster")
        self.schedule = verification.validate(self.project.get("verification", []))
        self.maximum = self.limit("max_rounds", 3)
        self.inventory = list(self.audit.inventory(self.task))
        boundary = project.boundary(self)
        if boundary:
            return boundary
        usage.reconcile(self.audit, self.inventory, self.job, identities_only=True)
        require(all((b["attempt"], b["round"]) <= (a, n) for _, b, _ in self.inventory),
                "unexpected future brief")
        require(not self.audit.errors, ", ".join(self.audit.errors))
        for path, brief, result in self.inventory:
            if result == "succeeded" and brief["run"] == "work":
                require(snapshots.roster(brief["roster"]) == snapshots.roster(self.roles)
                        and brief.get("schedule") == self.schedule,
                        "review roster or schedule changed")
        active = {p: b.get("identity") for p, b, r in self.inventory if r == "succeeded"}
        require(all(active.get(p) == token for p, token in self.state.get("prepared", {}).items()),
                "missing or replaced prepared run")
        pending = self.classify()
        if isinstance(pending, str):
            return pending
        work = self.folder + "work.brief.md"
        if work not in self.complete:
            require(not self.complete and not set(pending) - {work}, "runs before work")
            return self.group([self.prepare("work")])
        if pending and any(self.read(p).read_frontmatter()["launch"] == "native" for p in pending):
            # No decision or archive while a peer might still be active.
            history = optional(self.read(self.folder + "verification.json"))
            if (all(p in self.state.get("prepared", {}) for p in pending)
                    and not (history and load(history)[-1]["outcome"] in ("unrun", "interrupted"))):
                return pending
        try:
            tracked = findings(self.audit, self.inventory)
        except InvalidReport as error:
            if error.path.startswith(self.folder) and not pending:
                cause = "halt" if error.path.endswith("/decision.brief.md") else "failed"
                self.stop([(error.path, cause, "error")])
            raise
        self.pins = snapshots.inputs(self.audit, self.base)
        for path, brief, result in self.inventory:
            if result == "succeeded" and path.startswith(self.folder) and brief["run"] != "work":
                require(all(brief.get(k) == v for k, v in self.pins.items())
                        and brief["work_sha256"] == hashlib.sha256(
                            self.snapshot[self.folder + "work.md"]).hexdigest(),
                        "reviewed inputs changed, restore or reset")
        self.phase = "review"
        observations = verification.verify(self.audit, self.fd, self.folder, self.complete[work], self.phase)
        self.unchanged()
        due = [self.prepare("review", role) for role in self.roles
               if self.folder + "reviews/" + role["name"] + ".brief.md" not in self.complete]
        if due:
            return self.group(due)
        if pending:
            return pending
        decision = self.folder + "decision.brief.md"
        claims = frontmatter.parse_document(self.snapshot[self.folder + "work.md"])["checks"]
        disputed = (not self.roles and any(c["outcome"] != "passed" for c in claims)
                    or any(c["outcome"] == "passed" and r["check"]["id"] == c["command"]
                           and r["outcome"] != "passed" for c in claims for r in observations))
        route = SimpleNamespace(job=self.job.path, task=self.task, round=n, max_rounds=self.maximum,
            ambiguous=disputed or self.args.ambiguous or self.complete.get(decision, {}).get("ambiguous", False),
            decision=None, rejection=None, critical=False, high=False, plan=False, flagged=False)
        if (decision in self.complete and
                self.complete[decision].get("review_sha256") != self.review_hashes()):
            return self.stop([(decision, "halt", "error")])
        action = routing.from_job(route)
        if decision in self.complete and route.decision is None and action in ("revise", "reject"):
            return self.stop([(decision, "halt", "error")])
        if action == "decide":
            return self.group([self.prepare("decide")])
        if action == "halt":
            reason = self.read(self.folder + "decision.md").read_frontmatter()["halt_reason"]
            return self.stop([(decision, "halt", reason)])
        if action == "supersede":
            return self.stop([(decision, "halt", "error")])
        self.unchanged()
        self.state.pop("prepared", None)
        if action == "revise":
            self.row.update(round=n + 1, awaiting_work=True)
            return self.save("revise " + self.task)
        if action == "reject":
            reason = route.rejection or self.read(self.folder + "decision.md").read_frontmatter()["rejection"]
            if reason == "poor-attempt" and a < self.limit("max_attempts", 2):
                self.state["retrying"] = [self.task, a, n]
                self.save("retrying " + self.task)
                return self.retry()
            detail = next((p[:-9] + ".md" for p, b in self.complete.items()
                           if b["run"] != "work" and frontmatter.parse_document(
                               self.snapshot[b["output"]]).get("rejection") == reason),
                          self.folder + "decision.md")
            reason = "blocked" if reason == "blocked" else "attempts-exhausted"
            self.state.update(status="halted", halt=dict(reason=reason, task=self.task,
                                                         detail=detail, superseded=[]))
            return self.finish("rejected")
        require(action == "proceed", "unexpected route " + action)
        for ref, report in tracked["reports"].items():
            if ref.startswith(self.base + "attempts/%02d/" % a) and not ref.startswith(self.folder):
                if report["state"] == "open":
                    paths = [self.folder + "reviews/" + report["reviewer"] + ".brief.md"]
                    if decision in self.complete:
                        paths.append(decision)
                    return self.stop([(p, "halt", "error") for p in paths])
        self.phase = "finish"
        results = verification.verify(self.audit, self.fd, self.folder, self.complete[work], self.phase)
        if decision not in self.complete and any(
                c["outcome"] == "passed" and r["check"]["id"] == c["command"]
                and r["outcome"] != "passed" for c in claims for r in results):
            self.args.ambiguous = True
            return self.group([self.prepare("decide")])
        return self.finish("done")

    def finish(self, status):
        self.unchanged()
        self.row.update(status=status)
        expected = {p: (b, r) for p, b, r in self.inventory}
        inspect_task(self.audit, self.row, expected)
        carried = self.audit.evidence(self.row, expected)
        require(not self.audit.errors, ", ".join(self.audit.errors))
        runs = []
        for path, brief, result in sorted(self.inventory, key=lambda item: item[1]["started"]):
            entry = {k: brief.get(k) for k in ("reviewer", "provider", "model", "effort",
                                               "launch", "launch_reason", "identity")}
            if result == "succeeded":
                raw = self.read(brief["output"]).read_bytes()
                entry["sha256"] = hashlib.sha256(raw).hexdigest()
                if brief["run"] == "work":
                    entry["checks"] = frontmatter.parse_document(raw)["checks"]
                    observed = optional(self.read(path[:-len("work.brief.md")] + "verification.json"))
                    entry["verification"] = load(observed) if observed else []
            runs.append(dict(entry, brief=path, kind=brief["run"], result=result))
        path = self.base + "record.md"
        prior = self.audit.read(path, optional=True)
        record = dict(task=self.task, status=status, attempts=self.row["attempt"], **self.pins,
                      rounds=self.row["round"], runs=runs, carried_findings=sorted(carried),
                      finished=prior["finished"] if prior else now())
        require(not self.audit.errors, "invalid existing record")
        if status == "done":
            record["project_version"] = 1
            record["obligations"], record["handoff"] = project.capture(self, carried)
            if prior and "handoff" in prior:
                record["handoff"] = prior["handoff"]
        if status == "done" and self.task == "000-plan":
            routing.check_copies(self.job.path)
            draft = self.base + "output/"
            plan = self.read(draft + "plan.md")
            tasks = self.audit.task_ids(plan.label, plan.read_frontmatter())
            require(tasks and not self.audit.errors and len(self.rows) == 1, "invalid publication")
            for task in tasks:
                put(self.fd, "tasks/" + task + "/task.md", self.read(draft + "tasks/" +
                                                                     task + ".md").read_bytes())
                self.state["tasks"].append(dict(id=task, status="pending"))
            put(self.fd, "plan.md", plan.read_bytes())
        put(self.fd, path, document(record, "# Record: " + self.task + "\n"))
        self.unchanged()
        self.state.update(current_task=None)
        if all(row["status"] == "done" for row in self.state["tasks"]):
            self.state.update(status="done")
        return self.save(status + " " + self.task)
