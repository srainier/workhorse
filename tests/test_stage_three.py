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
        self.review("api")
        self.book()
        self.assertIn(key, (self.base / "record.md").read_text())
        self.assertIn(key, (self.rootdir / self.book()[0]).read_text())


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
