import json
from pathlib import Path
import subprocess
import support
import lifecyclesupport
import test_stage_two
from harness_run.frontmatter import parse_document


class Project(support.RootCase):
    call = test_stage_two.StageTwo.call
    book = test_stage_two.StageTwo.book
    report = test_stage_two.StageTwo.report
    review = test_stage_two.StageTwo.review

    def setUp(self):
        super().setUp()
        self.new_job(Path(self.job).name)

    def new_job(self, name):
        self.rootdir = Path(self.project_dir) / "jobs" / name
        self.job = str(self.rootdir)
        self.base = Path(self.task_path()).parent
        self.roles = [dict(name="api", type="reviewer", focus="api", provider="same")]
        self.task(reviewers=self.roles, max_rounds=1)
        self.folder = self.base / "attempts/01/rounds/01"
        row = dict(id=self.task_id, status="pending")
        self.write(self.rootdir / "job.md", support.document(dict(id=name, status="running",
                   current_task=None, tasks=[row], plan_imported=True)))
        self.write(self.rootdir / "plan.md", support.document(dict(tasks=[row])))
        self.work = dict(status="complete", checks=[])

    def show(self):
        return self.call("project", "--show")

    def apply(self, p, fail=False):
        return self.call("project", "--apply", json.dumps(p), fail=fail)

    def approve(self, p):
        self.apply(p, True)
        key = self.show()["pending"][self.rootdir.name]["id"]
        self.owner(approval=key)
        return self.apply(p)["id"]

    def rule(self, action="defer", **kw):
        return dict(dict(action=action, task=self.task_id, job=self.rootdir.name,
                         severity="H" if action == "defer" else "-", mode="delegate"), **kw)

    def defer(self, fail=False):
        self.report()
        self.book()
        ref = self.review("api", True)
        self.assertIn("decision", self.book()[0])
        self.write(self.folder / "decision.md", support.document(dict(status="complete",
                   decision="proceed", rulings=[dict(finding=ref, action="carry", reason="later")])))
        self.book(fail=fail)
        return ref

    def test_rejected_high_is_local(self):
        self.task(reviewers=self.roles, max_rounds=3)
        self.project(defaults={"max_attempts": 1})
        self.report()
        self.book()
        self.review("api", True, rejection="poor-attempt")
        path = self.folder / "reviews/api.md"
        path.write_text(path.read_text().replace("changes", "reject"))
        self.assertIn("rejected", self.book())
        self.assertTrue(parse_document((self.base / "record.md").read_bytes())["carried_findings"])
        self.call("audit")
        self.new_job("successor")
        self.assertFalse(self.show()["obligations"])
        self.report()

    def test_stage_two_carry_and_missing_project_fields(self):
        record = self.base / "record.md"
        fields = dict(task=self.task_id, status="done", runs=[dict(identity="a"*32)],
                      carried_findings=["tasks/004-x/attempts/01/rounds/01/reviews/api.md#H1"])
        self.write(record, support.document(fields))
        self.new_job("successor")
        self.assertFalse(self.show()["obligations"])
        self.report()
        for marker in (dict(project_version=1), dict(handoff={}), dict(obligations=[])):
            self.write(record, support.document(dict(fields, **marker)))
            self.call("project", "--gate", "release", fail=True)

    def test_interrupted_record_publication(self):
        import os
        self.owner([self.rule()])
        self.report()
        self.book()
        ref = self.review("api", True)
        self.book()
        self.write(self.folder / "decision.md", support.document(dict(status="complete",
                   decision="proceed", rulings=[dict(finding=ref, action="carry", reason="later")])))
        job = self.rootdir / "job.md"
        before = job.read_bytes()
        self.book()
        job.write_bytes(before)
        record = self.base / "record.md"
        tmp = self.base / ".record.md.tmp-a123456789bc"
        os.link(record, tmp)
        self.assertEqual(len(self.show()["obligations"]), 1)
        self.assertTrue(tmp.exists())
        self.book()
        self.assertFalse(tmp.exists())
        self.assertEqual(self.book(), "done")
        self.assertEqual(len(self.show()["decisions"]), 1)
        os.link(record, self.base / "other")
        self.call("project", "--show", fail=True)

    def test_reviewer_record_is_not_an_installation(self):
        import os
        from harness_run import locations, project
        path = self.folder / "reviews/record.md"
        self.write(path, "review")
        os.link(path, path.with_name(".record.md.tmp-123456789abc"))
        job = locations.locate_job(self.root, self.job)
        with self.assertRaisesRegex(support.HarnessError, "unsafe project evidence"):
            project.source(job, str(path.relative_to(self.rootdir)))

    def test_project_moved_during_publication(self):
        from unittest.mock import patch
        from harness_run import locations, project
        self.owner([self.rule("amend")])
        job = locations.locate_job(self.root, self.job)
        directory = Path(self.project_dir)
        put = project.put

        def move(fd, name, *args):
            if name == project.LOG:
                directory.rename(directory.with_name("moved"))
                directory.mkdir()
            put(fd, name, *args)

        with project.register(job) as reg:
            change = self.amendment()
            project.prepare_amendment(job, change)
            with patch.object(project, "put", move):
                with self.assertRaisesRegex(support.HarnessError, "project moved"):
                    reg.submit(change)

    def test_missing(self):
        ref = self.defer(True)
        state = self.show()
        self.assertFalse(state["obligations"])
        pending = state["pending"][self.rootdir.name]["id"]
        self.assertEqual(self.book(), "halted")
        self.project(owner_approval="forged")
        self.book("--resume", fail=True)
        self.owner(approval=pending)
        self.book("--resume")
        self.assertEqual(self.book(), "done")
        state = self.show()
        key, = state["unassigned"]
        self.assertEqual(state["obligations"][key]["ref"], ref)
        self.assertEqual(len(state["decisions"]), 2)

    def compete_with_gate(self, proposal):
        def start(*args):
            return subprocess.Popen([support.LAUNCHER, "project", "--job", self.job,
                "--data-root", self.root, *args], text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        # Two requesters must converge on one pending event.
        before = len(self.show()["decisions"])
        args = ["--apply", json.dumps(proposal)]
        requests = [start(*args) for _ in range(2)]
        for request in requests:
            request.communicate()
            self.assertEqual(request.returncode, 1)
        state = self.show()
        self.assertEqual(len(state["decisions"]), before + 1)
        request = state["pending"][self.rootdir.name]["id"]
        self.owner(approval=request)
        writers = [start(*args) for _ in range(2)]
        reader = start("--gate", "release")
        result, error = reader.communicate()
        for writer in writers:
            writer.communicate()
        self.assertEqual(sorted(w.returncode for w in writers), [0, 1])
        events = self.show()["decisions"]
        self.assertEqual(len(events), before + 2)
        applied = events[-1]["id"]
        if reader.returncode == 0:
            # The only eligible snapshot is after closure or before reopening.
            expected = applied if proposal["action"] == "close" else request
            self.assertEqual(json.loads(result)["head"], expected)
        else:
            self.assertIn("blocked by", error)
            self.assertIn(proposal["id"], error)
        return applied

    def test_successor(self):
        self.owner([self.rule()])
        self.defer()
        key, = self.show()["unassigned"]
        assign = dict(action="assign", id=key, previous=self.show()["obligations"][key]["revision"],
                      owner="Pat", jobs=["next"], milestones=["release"], reason="hold",
                      condition="repeat API test")
        revision = self.approve(assign)
        self.apply(assign, True)
        self.new_job("next")
        self.call("project", "--gate", "release", fail=True)
        self.call("project", "--gate", "unrelated")
        self.work["verified"] = {key: revision}
        self.assertIn(key, self.report()["obligations"])
        review, = self.book()
        self.assertIn(key, (self.rootdir / review).read_text())
        close = dict(action="close", id=key, previous=revision, reason="independent pass",
                     review=review[:-9] + ".md")
        self.apply(close, True)
        self.review("api", verified={key: revision})
        self.book()
        self.assertIn(key, (self.base / "record.md").read_text())
        revision = self.compete_with_gate(close)
        self.call("project", "--gate", "release")
        self.call("audit")
        self.compete_with_gate(dict(action="reopen", id=key, previous=revision, reason="reproduced"))
        self.call("project", "--gate", "release", fail=True)

    def amendment(self):
        return dict(action="amend", task=self.task_id, previous=None, reason="contract",
                    supersedes="old", replacement="new", urgent=True, rechecks=["api"])

    def test_urgent(self):
        self.owner([self.rule("amend")])
        plan = (self.rootdir / "plan.md").read_bytes()
        path, = self.book()
        token = parse_document((self.rootdir / path).read_bytes())["identity"]
        key = self.apply(self.amendment())["id"]
        self.assertIn("halt", self.book())
        self.book("--resume", fail=True)
        self.book("--resume", "--interrupt", token)
        self.assertTrue(list(self.base.glob("attempts.reset-*")))
        brief = self.report()
        self.assertEqual(brief["amendments"][0]["id"], key)
        self.book()
        self.assertEqual(self.book(), "halted")
        self.book("--resume")
        self.work.update(applied_amendments=[key], checks=[dict(command="api", outcome="passed",
                         revision="unknown", evidence="work.md")])
        self.write(self.folder / "work.md", support.document(self.work))
        self.book()
        self.review("api")
        self.book()
        self.assertEqual(self.book(), "done")
        self.assertEqual(plan, (self.rootdir / "plan.md").read_bytes())
        self.call("audit")

    def test_scope(self):
        rule = self.rule("amend")
        for i, rules in enumerate(([rule, rule], [dict(rule, mode="owner")],
                                   [dict(rule, job="other")], [dict(rule, severity="L")])):
            self.new_job("j" + str(i))
            rules = [dict(r, job=self.rootdir.name if r["job"] != "other" else "other") for r in rules]
            self.owner(rules)
            self.apply(self.amendment(), True)
            request = self.show()["pending"][self.rootdir.name]["id"]
            self.project(authority=[], owner_approval=request)
            self.owner(approval=request)
            self.apply(self.amendment(), True)
            config = Path(self.root) / "config.md"
            fields = parse_document(config.read_bytes())
            fields.setdefault("owner_withdrawals", []).append(request)
            config.write_text(support.document(fields))
            self.apply(dict(action="withdraw", request=request, reason="declined"))

    def test_concurrent_and_recover(self):
        self.owner([self.rule("amend", job="*")])
        jobs = [self.job]
        self.new_job("other")
        jobs.append(self.job)
        def command(job):
            return [support.LAUNCHER, "project", "--job", job, "--data-root", self.root,
                    "--apply", json.dumps(self.amendment())]
        processes = [subprocess.Popen(command(job), stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE) for job in jobs * 2]
        for process in processes:
            process.communicate()
        self.assertEqual(sorted(p.returncode for p in processes), [0, 0, 1, 1])
        self.assertEqual(len(self.show()["decisions"]), 2)
        view = Path(self.project_dir) / "obligations.md"
        old = view.read_bytes()
        change = self.amendment()
        change["previous"] = next(e["id"] for e in self.show()["decisions"] if e["job"] == "other")
        self.apply(change)
        view.write_bytes(old)
        self.call("project", "--show", fail=True)
        self.call("project", "--recover")
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in Path(self.project_dir).rglob("*")
                  if p.is_file()}
        self.call("audit")
        self.assertEqual(before, {p: (p.stat().st_mtime_ns, p.read_bytes())
                                  for p in Path(self.project_dir).rglob("*") if p.is_file()})

    def test_lock(self):
        import fcntl
        import os
        fd = os.open(self.project_dir, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.call("project", "--gate", "release", fail=True)
            self.book(fail=True)
            self.assertEqual(parse_document((self.rootdir / "job.md").read_bytes())["status"], "running")
        finally:
            os.close(fd)
        self.call("project", "--gate", "release")

    def test_severity_and_archived_reference(self):
        self.owner([self.rule()])
        ref = self.defer()
        key, = self.show()["unassigned"]
        change = dict(id=key, previous=self.show()["obligations"][key]["revision"],
                      action="severity", severity="M", reason="smaller scope")
        self.approve(change)
        self.assertEqual(self.show()["obligations"][key]["history"], ["H", "M"])
        path = self.rootdir / "job.md"
        state = parse_document(path.read_bytes())
        state.update(status="running")
        state["tasks"][0]["status"] = "pending"
        path.write_text(support.document(state))
        self.assertIn("reset", self.book())
        self.assertEqual(self.show()["unassigned"], [key])
        self.assertIn(key, self.show()["handoff"])
        self.call("audit")
        archive, = self.base.glob("attempts.reset-*")
        report = archive / ref.split("#")[0].split("attempts/")[1]
        original = self.rootdir
        old = self.show()["obligations"][key]
        self.report()
        self.book()
        self.review("api", True)
        self.new_job("after-reset")
        citation = self.report()["obligations"][key]
        self.assertEqual(citation["ref"], ref)
        self.assertEqual(citation["resolved_ref"], str(report.relative_to(original)) + "#H1")
        self.assertEqual(citation["generation"], old["generation"])
        self.assertEqual(citation["sha256"], old["sha256"])
        report.write_text("replaced")
        self.call("project", "--gate", "release", fail=True)
        self.call("audit", fail=True)

    def test_unpinned_and_changed_request(self):
        self.project(authority=[self.rule("amend")])
        p = self.amendment()
        self.apply(p, True)
        request = self.show()["pending"][self.rootdir.name]["id"]
        self.project(authority=[self.rule("amend")], owner_approval=request)
        self.apply(p, True)
        self.owner(approval=request)
        self.apply(dict(p, replacement="different"), True)
        self.apply(p)
        self.apply(p, True)
        self.new_job("unrelated")
        self.apply(p, True)

    def test_confirmation_and_pins(self):
        self.owner([self.rule("amend")])
        first = self.apply(self.amendment())["id"]
        second = self.apply(dict(self.amendment(), previous=first, replacement="newest"))["id"]
        self.work.update(applied_amendments=[first, second])
        self.report()
        self.book()
        self.assertEqual(self.book(), "halted")
        self.book("--resume")
        import time
        time.sleep(1.01)  # §19 archive names have one-second granularity.
        self.work.update(applied_amendments=[second, first], checks=[dict(command="api",
                         outcome="passed", revision="unknown", evidence="work.md")])
        self.write(self.folder / "work.md", support.document(self.work))
        self.book()
        self.assertEqual(self.book(), "halted")
        plan = self.rootdir / "plan.md"
        plan.write_bytes(plan.read_bytes() + b"tampered")
        self.call("audit", fail=True)
        self.book("--resume", fail=True)

    def test_unsafe_register(self):
        import os
        path = Path(self.project_dir) / "decisions.md"
        for make in (lambda: path.symlink_to("project.md"), lambda: os.mkfifo(path),
                     lambda: os.link(path.parent / "project.md", path),
                     lambda: path.write_bytes(b"x" * 1048577)):
            make()
            self.call("project", "--show", fail=True)
            path.unlink()
        self.call("project", "--apply", '{"action":"assign","action":"amend"}', fail=True)
        self.call("project", "--gate", "../release", fail=True)

    def test_successor_planning(self):
        self.owner([self.rule()])
        ref = self.defer()
        key, = self.show()["unassigned"]
        self.approve(dict(action="assign", id=key, previous=self.show()["obligations"][key]["revision"],
                          reason="gate", owner="Pat", jobs=["planning"], milestones=["release"],
                          condition="repeat API"))
        self.task_id = "000-plan"
        self.new_job("planning")
        self.task(type="planner", reviewers=self.roles)
        path = self.rootdir / "job.md"
        path.write_text(path.read_text().replace("plan_imported: true", "plan_imported: false"))
        (self.rootdir / "plan.md").unlink()
        self.assertEqual(self.report()["obligations"][key]["ref"], ref)
        self.write(self.base / "output/plan.md", support.document(dict(tasks=[dict(id="001-api")])))
        self.write(self.base / "output/tasks/001-api.md", support.document(dict(id="001-api",
                   type="worker", reviewers=[])))
        review, = self.book()
        self.assertIn(key, (self.rootdir / review).read_text())
        self.review("api", verified={key: self.show()["obligations"][key]["revision"]})
        self.book()
        self.assertIn(key, (self.base / "record.md").read_text())
        self.assertIn(key, (self.rootdir / self.book()[0]).read_text())
        revision = self.show()["obligations"][key]["revision"]
        self.apply(dict(action="close", id=key, previous=revision, reason="plan only",
                        review=review[:-9] + ".md"), True)
        self.assertFalse(self.show()["pending"])


    def test_required_schedule(self):
        rules = [self.rule("amend")]
        self.owner(rules)
        check = dict(id="api", phases=["review", "finish"], file="api.json", kind="json",
                     seconds=3, required=True)
        self.project(authority=rules, verification=[check])
        key = self.apply(self.amendment())["id"]
        self.project(authority=rules)
        self.book(fail=True)
        self.project(authority=rules, verification=[check])
        self.book("--resume")
        self.write(self.base / "output/api.json", "{}")
        self.write(self.folder / "work.md", support.document(dict(status="complete",
                   applied_amendments=[key], checks=[dict(command="api", revision="known",
                   outcome="passed", evidence="work.md")])))
        self.book()
        self.review("api")
        self.book()
        rows = json.loads((self.folder / "verification.json").read_text())
        self.assertEqual([(r["phase"], r["outcome"]) for r in rows],
                         [("review", "passed"), ("finish", "passed")])
        self.call("audit")

    def test_rollback(self):
        self.owner([self.rule()])
        self.defer()
        for name in ("obligations.md", "decisions.md"):
            (Path(self.project_dir) / name).unlink()
        self.call("project", "--gate", "release", fail=True)
        self.call("audit", fail=True)

    def test_competing_carries_and_updates(self):
        rules = [self.rule(job="*"), self.rule("severity", job="*", severity="*")]
        self.owner(rules)
        jobs = []
        for name in ("one", "two"):
            self.new_job(name)
            jobs.append(self.job)
            self.report()
            self.book()
            ref = self.review("api", True)
            self.book()
            self.write(self.folder / "decision.md", support.document(dict(status="complete",
                       decision="proceed", rulings=[dict(finding=ref, action="carry", reason="later")])))

        def compete(commands):
            running = [subprocess.Popen(
                       [support.LAUNCHER, *args, "--job", job, "--data-root", self.root],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE) for job, args in commands]
            for proc in running:
                proc.communicate()
            return sorted(proc.returncode for proc in running)

        self.assertEqual(compete([(job, ["book", "--orchestrator", "claude"])
                                  for job in jobs * 2]), [0, 0, 0, 0])
        items = self.show()["obligations"]
        self.assertEqual(len(items), 2)
        key = next(iter(items))
        change = dict(action="severity", id=key, previous=items[key]["revision"], reason="impact")
        self.assertEqual(compete([(job, ["project", "--apply", json.dumps(dict(change, severity=s))])
                                  for job, s in zip(jobs, "ML")]), [0, 1])
        self.assertEqual(len(self.show()["obligations"][key]["history"]), 2)


    def test_multi_page_handoff(self):
        from harness_run import project, files
        item = dict(revision="a"*64, job="source", ref="review.md#H1", generation="b"*32,
                    sha256="c"*64, severity="H", condition="é"*300000)
        items = {str(i): item for i in range(3)}
        pages = project.handoff_pages(items, "a"*64)
        self.assertEqual(len(pages), 3)
        recovered = {}
        for path, data in pages.items():
            self.assertLessEqual(len(data), files.MAX_FILE_BYTES)
            recovered.update(json.loads(data))
        self.assertEqual(items, recovered)

    def test_duplicate_batch(self):
        self.owner([self.rule()])
        self.roles.append(dict(self.roles[0], name="peer"))
        self.task(reviewers=self.roles, max_rounds=1)
        self.report()
        self.book()
        refs, n = [], 80
        for role in self.roles:
            name = role["name"]
            path = self.folder / ("reviews/" + name + ".md")
            self.write(path, support.document(dict(status="complete", reviewer=name,
                       verdict="changes", findings={"high": n}),
                       "\n".join("### H%d [high] finding" % i for i in range(1, n+1))))
            refs.append([str(path.relative_to(self.rootdir)) + "#H%d" % i for i in range(1, n+1)])
        self.book()
        links = [dict(left=a, right=b, reason="same failure") for a, b in zip(*refs)]
        rulings = [dict(action="carry", reason="later", finding=r) for group in refs for r in group]
        self.write(self.folder / "decision.md", support.document(dict(status="complete",
                   decision="proceed", rulings=rulings, duplicate_links=links)))
        self.book()
        self.assertEqual(self.book(), "done")
        items = self.show()["obligations"]
        self.assertEqual(len(items), 2*n)
        for item in items.values():
            edge, = item["links"]
            self.assertIn(item["ref"], (edge["left"], edge["right"]))
        self.new_job("other")
        risks = self.report()["obligations"]
        head = risks["snapshot"]
        self.assertEqual(set(self.call("project", "--show", "--at", head)["handoff"]), set(items))
        page = self.rootdir / "handoffs" / head / "1.json"
        self.assertEqual(risks["pages"], 1)
        self.assertEqual(set(json.loads(page.read_bytes())), set(items))
        review, = self.book()
        self.assertEqual(parse_document((self.rootdir / review).read_bytes())["obligations"], risks)
        page.write_bytes(b"{}")
        self.call("timing", "launch", "--source", "native", "--brief", review, fail=True)
        self.call("audit", fail=True)
        self.book(fail=True)

    def test_assignment_control_characters(self):
        self.owner([self.rule()])
        self.defer()
        item, = self.show()["obligations"].values()
        p = dict(action="assign", id=item["id"], previous=item["revision"], reason="risk",
                 owner="Sam", condition="check\b\f\\b\\f\u2028\u0085\u007f\ufeff\u009b\ufffe",
                 jobs=["next"], milestones=["release"])
        self.apply(dict(p, condition="bad\ud800"), True)
        self.assertFalse(self.show()["pending"])
        self.approve(p)
        self.new_job("next")
        self.assertEqual(self.report()["obligations"][item["id"]]["condition"], p["condition"])

    def test_foreign_registers(self):
        for name in ("obligations.md", "decisions.md"):
            path = Path(self.project_dir) / name
            path.write_text("owner notes")
            result = subprocess.run([support.LAUNCHER, "project", "--job", self.job,
                                     "--data-root", self.root, "--show"], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("foreign " + name, result.stderr)
            self.assertEqual(path.read_text(), "owner notes")
            path.unlink()

    def test_forbidden_and_batch(self):
        poison = "\b\f\u2028\u0085\u007f\ufeff\u009b\ufffe"
        self.report()
        self.book()
        path = self.folder / "reviews/api.md"
        n = 240
        self.write(path, support.document(dict(status="complete", reviewer="api",
                   verdict="changes", findings={"high": n}),
                   "\n".join("### H%d [high] finding" % i for i in range(1, n+1))))
        self.book()
        rulings = [dict(action="carry", reason="supported " + poison,
                   finding=str(path.relative_to(self.rootdir)) + "#H%d" % i) for i in range(1, n+1)]
        self.write(self.folder / "decision.md", support.document(dict(status="complete",
                   decision="proceed", rulings=rulings)))
        self.book(fail=True)
        self.assertEqual(parse_document((self.rootdir / "job.md").read_bytes())["halt"]["reason"],
                         "needs-human")
        self.owner(approval=self.show()["pending"][self.rootdir.name]["id"])
        self.book("--resume")
        self.assertEqual(self.book(), "done")
        self.assertEqual(len(self.show()["obligations"]), n)
        self.assertEqual(len(self.show()["decisions"]), 2)
        self.new_job("other")
        change = dict(self.amendment(), replacement=poison + " new")
        self.approve(change)
        self.assertEqual(self.book(), "halted")
        brief, = self.book("--resume")
        fields = parse_document((self.rootdir / brief).read_bytes())
        self.assertEqual(fields["amendments"][0]["replacement"], change["replacement"])
        head = fields["obligations"]["snapshot"]
        self.assertEqual(len(self.call("project", "--show", "--at", head)["handoff"]), n)

    def test_history_without_owner_trust(self):
        self.owner([self.rule()])
        self.defer()
        key, = self.show()["unassigned"]
        event = dict(action="assign", id=key, previous=self.show()["obligations"][key]["revision"],
                     reason="owner", owner="Pat", condition="pass", jobs=["next"], milestones=[])
        self.approve(event)
        self.assertIn(key, self.call("project", "--gate", "release")["unassigned"])
        self.assertIn(key, self.call("audit")["unassigned"])
        # Keep a fully consistent chain and view, as a writer of projects/ could do.
        config = Path(self.root) / "config.md"
        fields = parse_document(config.read_bytes())
        for missing in (dict(owner_approvals=[], owner_approval=None), dict(authority_pins={})):
            config.write_text(support.document(dict(fields, **missing)))
            self.call("project", "--show", fail=True)
            self.call("project", "--gate", "release", fail=True)
            self.call("audit", fail=True)

    def test_origin_and_withdrawal(self):
        self.owner([self.rule(), self.rule("severity", job="other", severity="H")])
        self.defer()
        key, = self.show()["unassigned"]
        self.new_job("other")
        self.apply(dict(action="severity", id=key, previous=self.show()["obligations"][key]["revision"],
                   reason="smaller scope", severity="L"), True)
        state = self.show()
        self.assertEqual(state["obligations"][key]["severity"], "H")
        self.apply(dict(action="withdraw", request=state["pending"]["other"]["id"],
                        reason="hide"), True)

    def test_interrupted_link_and_loss(self):
        import os
        self.owner([self.rule("amend")])
        self.apply(self.amendment())
        base = self.rootdir.parent.parent
        for name in ("decisions.md", "obligations.md"):
            peer = base / ("." + name + ".tmp-123456789abc")
            os.link(base / name, peer)
            self.call("project", "--show", fail=True)
            self.call("project", "--recover")
            self.assertFalse(peer.exists())
        for name in ("decisions.md", "obligations.md"):
            (base / name).unlink()
        self.new_job("other")
        self.call("project", "--show", fail=True)
        self.call("audit", fail=True)
        self.book(fail=True)

    def test_archive(self):
        self.owner([self.rule("amend", job="*")])
        for i in range(14):
            self.new_job("archive-%d" % i)
            self.apply(dict(self.amendment(), replacement="a" * 80000))
        self.assertEqual(len(self.show()["decisions"]), 14)
        page, = self.rootdir.parent.parent.glob("decisions-*.md")
        page.write_bytes(page.read_bytes() + b"!")
        self.call("project", "--show", fail=True)

    def test_invalid_observations(self):
        from harness_run.project import verify_report
        from harness_run.errors import HarnessError
        p = dict(id="risk", previous="version")
        good = dict(status="complete", verdict="approve", verified={"risk": "version"})
        for change in (dict(status="halt"), dict(verdict="changes"), dict(verified={}),
                       dict(verified={"risk": "old"})):
            with self.assertRaises(HarnessError):
                verify_report(support.document(dict(good, **change)).encode(), p)
        self.owner([self.rule()])
        self.defer()
        key, = self.show()["unassigned"]
        rev = self.approve(dict(action="assign", id=key, previous=self.show()["obligations"][key]["revision"],
                           owner="Pat", jobs=["next"], milestones=["release"], reason="risk", condition="pass"))
        self.new_job("next")
        self.report()
        review, = self.book()
        self.review("api")
        close = dict(action="close", id=key, previous=rev, review=review[:-9]+".md", reason="claim")
        self.apply(close, True)
        self.book()
        self.call("audit")
        self.apply(close, True)
        self.assertFalse(self.show()["pending"])

    def test_native_dispatch_and_open_clock(self):
        self.owner([self.rule("amend")])
        brief, = self.book()
        token = parse_document((self.rootdir / brief).read_bytes())["identity"]
        args = ("timing", "launch", "--source", "native", "--brief", brief)
        launch = self.call(*args)
        self.apply(self.amendment())
        self.call("audit", fail=True)
        self.assertIn("halt", self.book())
        self.book("--resume", "--interrupt", token, fail=True)
        self.call("timing", "interrupt", "--run", launch["run"])
        self.call(*args, fail=True)
        self.assertIn("reset", self.book("--resume", "--interrupt", token))

    def test_native_pending(self):
        brief, = self.book()
        self.apply(self.amendment(), True)
        self.call("timing", "launch", "--source", "native", "--brief", brief, fail=True)

    def test_check_replacement(self):
        rules = [self.rule("amend")]
        self.owner(rules)
        check = dict(id="api", phases=["review"], file="api.json", kind="json", seconds=3, required=True)
        self.project(authority=rules, verification=[check])
        first = self.apply(self.amendment())["id"]
        self.project(authority=rules, verification=[dict(check, seconds=30)])
        self.book(fail=True)
        self.approve(dict(self.amendment(), previous=first, replace_checks=True))
        self.assertIn("work.brief", self.book("--resume")[0])


    def test_citation_hashes_and_generation(self):
        self.owner([self.rule()])
        self.defer()
        for path in (self.folder / "decision.md", self.folder / "reviews/api.brief.md",
                     self.folder / "reviews/api.md"):
            data = path.read_bytes()
            path.write_bytes(data + b"modified")
            self.call("project", "--gate", "release", fail=True)
            path.write_bytes(data)
        brief = self.folder / "reviews/api.brief.md"
        raw = parse_document(brief.read_bytes())
        raw["identity"] = "f"*32
        brief.write_text(support.document(raw))
        self.call("project", "--show", fail=True)

    def test_published_contract_and_plan_review(self):
        self.owner([self.rule("amend")])
        state = self.rootdir / "job.md"
        state.write_text(state.read_text().replace("plan_imported: true", "plan_imported: false"))
        output = self.rootdir / "tasks/000-plan/output"
        self.write(output / "plan.md", "different")
        self.write(output / "tasks/004-x.md", (self.base / "task.md").read_bytes())
        self.apply(self.amendment(), True)
        self.write(output / "plan.md", (self.rootdir / "plan.md").read_bytes())
        self.apply(self.amendment())

    def test_stale_scope_and_assignment(self):
        self.owner([self.rule()])
        self.defer()
        key, = self.show()["unassigned"]
        item = self.show()["obligations"][key]
        assign = dict(action="assign", id=key, previous=item["revision"], owner="Pat",
                      jobs=["next"], milestones=["release"], reason="owner", condition="pass")
        first = self.approve(assign)
        self.new_job("next")
        self.report()
        review, = self.book()
        # Late reassignment cannot turn an old review into a verification.
        latest = self.approve(dict(assign, previous=first, jobs=["next"], condition="more"))
        self.review("api", verified={key: latest})
        self.book("--resume")
        self.call("audit")
        close = dict(action="close", id=key, previous=latest, review=review[:-9]+".md", reason="claim")
        self.apply(close, True)
        self.assertFalse(self.show()["pending"])
        from harness_run import locations, project
        from harness_run.errors import HarnessError
        with project.register(locations.locate_job(self.root, self.job)) as reg:
            with self.assertRaisesRegex(HarnessError, "unassigned"):
                reg.scope("stranger", dict(close, observation={}))


    def test_earlier_review_and_unresolved_peer(self):
        self.owner([self.rule(job="*")])
        self.defer()
        key, = self.show()["unassigned"]
        rev = self.approve(dict(action="assign", id=key, previous=self.show()["obligations"][key]["revision"],
                           owner="Pat", jobs=["next", "conflict"], milestones=["release"],
                           reason="risk", condition="pass"))
        for name in ("next", "conflict"):
            self.new_job(name)
            self.roles.append(dict(self.roles[0], name="peer"))
            self.task(reviewers=self.roles, max_rounds=2 if name == "next" else 1)
            self.report()
            self.book()
            review = self.review("api", verified={key: rev}).split("#")[0]
            ref = self.review("peer", True)
            self.book()
            if name == "next":
                self.folder = self.folder.parent / "02"
                self.report()
                self.book()
                self.review("api")
                self.review("peer", resolved=[ref])
            else:
                self.write(self.folder / "decision.md", support.document(dict(status="complete",
                           decision="proceed", rulings=[dict(finding=ref, action="carry", reason="later")])))
            self.assertIn("done", self.book())
            self.call("audit")
            self.apply(dict(action="close", id=key, previous=rev, review=review, reason="claim"), True)
            self.assertFalse(self.show()["pending"])


class LiveReview(lifecyclesupport.LifecycleCase):
    def test_urgent_cli_group(self):
        from harness_run.project import identity
        root = Path(self.job)
        row = dict(id="004-x", status="running", attempt=1, round=1)
        self.write(root / "job.md", support.document(dict(status="running", plan_imported=True,
                   tasks=[row], current_task="004-x")))
        self.write(root / "plan.md", support.document(dict(tasks=[row])))
        self.task(reviewers=[dict(name=name, focus="test", type="reviewer", launch="cli")
                             for name in ("review", "peer")])
        rules = [dict(action="amend", job=root.name, task="004-x", mode="delegate", severity="-")]
        self.config(authority_pins=dict(demo=identity(rules)))
        self.write(root.parent.parent / "project.md", support.document(dict(name="demo",
                   workspaces=[], authority=rules)))

        def call(*args, fail=False):
            result = self.launcher(*args, "--job", self.job, "--data-root", self.root)
            self.assertEqual(result.returncode, int(fail), result.stderr)
            if not fail:
                return json.loads(result.stdout)

        book = ("book", "--orchestrator", "claude")
        call(*book)
        self.write(self.paths()["output"], support.document(dict(status="complete", checks=[])))
        paths = [str(root / p) for p in call(*book)]
        self.scenario({name: [{"wait_for": self.sig("release")}] + lifecyclesupport.codex_success(
            lifecyclesupport.REVIEW_OK.replace("reviewer: review", "reviewer: " + name),
            write=False) for name in ("review", "peer")})
        launched = self.start(*paths)
        self.assertEqual(launched.returncode, 0, launched.stderr)
        try:
            call("project", "--apply", json.dumps(dict(action="amend", task="004-x", previous=None,
                urgent=True, reason="break", supersedes="A", replacement="B", rechecks=["test"])))
            self.assertIn("halt", call(*book))
            call(*book, "--resume", fail=True)
            self.assertTrue(all(Path(p).exists() for p in paths))
        finally:
            self.go("release")
            self.finished(*paths)
        self.assertIn("reset", call(*book, "--resume"))
        self.assertTrue(list(Path(self.task_dir).glob("attempts.reset-*")))

    def request_amendment(self):
        root = Path(self.job)
        row = dict(id="004-x", status="running", attempt=1, round=1)
        self.write(root / "job.md", support.document(dict(status="running", plan_imported=True,
                   tasks=[row], current_task="004-x")))
        self.write(root / "plan.md", support.document(dict(tasks=[row])))
        proposal = dict(action="amend", task="004-x", previous=None, urgent=True, reason="risk",
                        supersedes="A", replacement="B", rechecks=["test"])
        result = self.launcher("project", "--job", self.job, "--data-root", self.root,
                               "--apply", json.dumps(proposal))
        self.assertIn("owner approval required", result.stderr)

    def test_cli_pending(self):
        brief = self.brief(identity="a" * 32)
        self.request_amendment()
        result = self.start(brief)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pending owner decision", result.stdout)

    def test_second_dispatch(self):
        import io
        from unittest.mock import patch
        from harness_run import cli, lifecycle
        brief = self.brief(identity="a" * 32)
        prepare = lifecycle.launch.prepare
        def race(*args, **kw):
            plan = prepare(*args, **kw)
            self.request_amendment()
            return plan
        output = io.StringIO()
        with patch.object(lifecycle.launch, "prepare", race):
            status = cli.main(["start", "--data-root", self.root, "--no-path-lookup", brief],
                              output, output)
        self.assertNotEqual(status, 0)
        self.assertIn("pending owner decision", output.getvalue())

    def test_contention_does_not_consume_brief(self):
        import io
        from unittest.mock import patch
        from harness_run import cli, project
        brief = self.brief(identity="a" * 32)
        dispatch = project.dispatch
        for blocked in (1, 2):
            calls = []
            def busy(job, fields):
                calls.append(job)
                if len(calls) == blocked:
                    raise project.Busy("project busy, retry the same command")
                dispatch(job, fields)
            output = io.StringIO()
            with patch.object(project, "dispatch", busy):
                status = cli.main(["start", "--data-root", self.root, "--no-path-lookup", brief],
                                  output, output)
            self.assertNotEqual(status, 0)
            self.assertIn("project busy", output.getvalue())
            self.assertFalse((Path(brief).parent / "work.cli").exists())
