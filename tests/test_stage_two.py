import json
from pathlib import Path
import subprocess

import support
import lifecyclesupport as lifecycle_support
from harness_run import frontmatter, verification


class StageTwo(support.RootCase):
    def setUp(self):
        super().setUp()
        self.rootdir = Path(self.job)
        self.base = Path(self.task_path()).parent
        self.roles = [dict(name=k, type="reviewer", focus=k + " boundaries", provider="same")
                      for k in ("api.v1", "security")]
        self.task(reviewers=self.roles)
        self.row = dict(id=self.task_id, status="running", attempt=1, round=1)
        self.start = support.document(dict(id=self.rootdir.name, status="running",
            current_task=self.task_id, tasks=[self.row], plan_imported=True))
        self.write(self.rootdir / "job.md", self.start)
        self.write(self.rootdir / "plan.md", support.document(dict(tasks=[self.row])))
        self.folder = self.base / "attempts/01/rounds/01"
        self.spec = dict(id="schema", phases=["review", "finish"], file="api.json", kind="json",
                         seconds=3, required=True, lock="schema")
        self.work = dict(status="complete", checks=[])

    def call(self, *args, fail=False):
        result = subprocess.run([support.LAUNCHER, *args, "--job", self.job] +
            ([] if args[0] == "audit" else ["--data-root", self.root]),
            text=True, capture_output=True)
        self.assertEqual(result.returncode, int(fail), result.stderr + result.stdout)
        return None if fail or not result.stdout.strip() else json.loads(result.stdout)

    def book(self, *args, **kw):
        return self.call("book", "--orchestrator", "claude", *args, **kw)

    def review(self, name, high=False, **extra):
        path = self.folder / "reviews" / (name + ".md")
        fields = dict(status="complete", reviewer=name, verdict="changes" if high else "approve",
                      findings={"high": int(high)}, **extra)
        self.write(path, support.document(fields, "### H1 [high] API" if high else "clean"))
        return str(path.relative_to(self.rootdir)) + "#H1"

    def report(self):
        path, = self.book()
        before = (self.rootdir / path).read_bytes()
        self.assertEqual(self.book(), [path])
        self.assertEqual(before, (self.rootdir / path).read_bytes())
        self.write(self.folder / "work.md", support.document(self.work))
        return frontmatter.parse_document(before)

    def test_revision(self):
        self.project(verification=[self.spec])
        artifact = self.base / "output/api.json"
        self.write(artifact, "bad")
        self.report()
        self.book(fail=True)
        self.write(artifact, "{}")
        self.assertEqual(len(self.book()), 2)
        ref = self.review("api.v1", True)
        self.review("security")
        self.assertIn("revise", self.book())
        self.folder = self.folder.parent / "02"
        self.write(artifact, '{"boundary":1}')
        self.report()
        briefs = self.book()
        self.assertEqual(len(briefs), 2)
        for path, role in zip(briefs, self.roles):
            text = (self.rootdir / path).read_text()
            self.assertIn(role["focus"], text)
            self.assertIn("01/reviews/" + role["name"] + ".md", text)
            self.assertIn("changed boundaries", text)
            self.assertEqual(text.count("02/reviews/"), 1)
        self.review("api.v1", resolved=[ref])
        self.review("security")
        saved = (self.rootdir / "job.md").read_bytes()
        self.assertIn("done", self.book())
        record = self.base / "record.md"
        raw = record.read_bytes()
        self.assertEqual(len(frontmatter.parse_document(raw)["runs"]), 6)
        (self.rootdir / "job.md").write_bytes(saved)
        self.book()
        self.assertEqual(record.read_bytes(), raw)
        self.assertEqual(self.call("findings", "--task", self.task_id)["reports"][ref]["state"],
                         "verified")
        self.call("audit")
        self.write(artifact, "[]")
        self.call("audit", fail=True)

    def test_links(self):
        self.task(reviewers=self.roles, max_rounds=1)
        self.report()
        self.book()
        a, b = [self.review(r["name"], True) for r in self.roles]
        links = [dict(left=a, right=b, reason="same API")]
        self.review("security", True, duplicate_links=links)
        self.book(fail=True)
        self.review("security", True)
        self.assertIn("decision", self.book()[0])
        fields = dict(status="complete", decision="proceed", duplicate_links=links,
                      rulings=[dict(finding=r, action="carry", reason="supported") for r in (a, b)])
        self.write(self.folder / "decision.md", support.document(fields))
        result = self.call("findings", "--task", self.task_id)
        self.assertEqual(set(result["reports"]), {a, b})
        self.assertEqual(result["links"], [dict(links[0], by=str(
            (self.folder / "decision.md").relative_to(self.rootdir)))])
        self.book()
        self.assertEqual(frontmatter.parse_document((self.base / "record.md").read_bytes())
                         ["carried_findings"], [a, b])
        self.call("audit")

    def test_usage(self):
        path, = self.book()
        def token():
            return frontmatter.parse_document((self.rootdir / path).read_bytes())["identity"]
        old = token()
        row = dict(job="demo/" + self.rootdir.name, identity=old, brief=path,
                   source="export", provider="claude", tokens=dict(input=0), cost=None)
        def merge(*rows):
            self.write(Path(self.root) / "input.json", json.dumps(rows))
            return self.call("import-usage", "--source", "input.json")
        self.assertEqual(merge(row)["observations"], 1)
        self.book("--interrupt", old)
        self.assertIn("superseded", merge(row)["paths"][old])
        self.book()
        self.assertNotEqual(token(), old)
        replacement = dict(row, identity=token(), cost=dict(kind="estimated", amount="0.23",
                           currency="USD", basis="fixture"), tokens={"output": 42})
        for _ in range(2):
            self.assertEqual(merge(row, replacement, row)["observations"], 2)
        self.assertEqual(merge(dict(row, identity=None))["unknown"], 1)
        ledger = json.loads((self.rootdir / "usage.json").read_text())
        self.assertEqual(ledger, {old: row, token(): replacement})
        self.call("audit")
        for bad in (dict(row, tokens={"input": -1}), dict(row, tokens={"input": 5}),
                    dict(row, job="demo/other"), dict(row, tokens={"input": True})):
            self.write(Path(self.root) / "input.json", json.dumps([bad]))
            self.call("import-usage", "--source", "input.json", fail=True)
        self.assertEqual(json.loads((self.rootdir / "usage.json").read_text()), ledger)
        (self.base / "attempts").rename(self.base / "attempts.reset-20260101-120000")
        self.assertIn("reset-", merge(row)["paths"][old])

    def test_checks(self):
        self.work["checks"] = [dict(command=k, outcome=k, revision="dirty:api unknown:db",
            evidence="work.md") for k in ("passed", "failed", "blocked", "unrun")]
        self.report()
        self.book()
        from harness_run.evidence import checks
        parsed = checks(frontmatter.parse_document((self.folder / "work.md").read_bytes()))
        self.assertEqual(parsed, self.work["checks"])
        for changes in (dict(duplicate_links=[]), dict(checks=None)):
            self.write(self.folder / "work.md", support.document(dict(self.work, **changes)))
            self.call("findings", "--task", self.task_id, fail=True)

    def test_retry(self):
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security", rejection="poor-attempt")
        path = self.folder / "reviews/security.md"
        path.write_text(path.read_text().replace("approve", "reject"))
        self.write(self.base / "output/temp", "old")
        self.assertIn("retry", self.book())
        self.assertEqual((self.base / "attempts/01/rejected-output/temp").read_text(), "old")
        self.folder = self.base / "attempts/02/rounds/01"
        self.report()
        self.book()
        for role in self.roles:
            self.review(role["name"])
        self.book()
        self.call("audit")

    def test_invalid_checks(self):
        self.report()
        valid = dict(command="test", outcome="passed", revision="abc", evidence="work.md")
        for checks in ([valid, valid], [dict(valid, revision="")], [dict(valid, outcome="good")],
                       [dict(valid, evidence="../x")], [dict(valid, evidence="output/missing")]):
            self.write(self.folder / "work.md", support.document(dict(status="complete", checks=checks)))
            self.call("findings", "--task", self.task_id, fail=True)

    def test_lock(self):
        import os
        import sys
        import uuid
        from unittest.mock import patch
        with patch.object(verification.runnerclock, "sample",
                          side_effect=[[0, 1], [0, 2001], [0, 2002], [0, 2022]]):
            timing = verification.execute(self.spec, b"{}")
            self.assertEqual((timing["wait_ms"], timing["execution_ms"]), (2000, 20))
        # The child announces entry from inside the protected program, then
        # waits on a file gate. It cannot finish before the contention probe.
        lock = uuid.uuid4().hex
        gate = Path(self.tmp) / "gate"
        program = ("import os,time; print('ready',flush=True); "
                   "\nwhile not os.path.exists(%r): time.sleep(.01)" % str(gate))
        code = """import sys,json
sys.path.insert(0, %r)
from harness_run import verification as v
v.PROGRAMS['json'] = %r
v.subprocess.DEVNULL = None
print(json.dumps(v.execute(%r, b'{}')))
""" % (os.path.join(support.REPO, "lib"), program, dict(self.spec, lock=lock, seconds=10))
        with subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE,
                              text=True) as owner:
            self.assertEqual(owner.stdout.readline().strip(), "ready")
            try:
                got = verification.execute(dict(self.spec, lock=lock, wait=1), b"{}")
                self.assertEqual(got["outcome"], "lock-timeout")
                self.assertGreaterEqual(got["wait_ms"], 950)
                self.assertIsNone(got["execution_ms"])
                other = verification.execute(dict(self.spec, lock=lock+"a"), b"{}")
                self.assertEqual(other["outcome"], "passed")
            finally:
                gate.touch()
            self.assertEqual(json.loads(owner.stdout.readline())["outcome"], "passed")
        self.assertEqual(verification.execute(dict(self.spec, lock=lock), b"{}")["outcome"], "passed")

    def test_timeout(self):
        from unittest.mock import patch
        marker = Path(self.tmp) / "child"
        command = ("import os,time\nif not os.fork():\n time.sleep(1.2)\n open(%r,'w').close()"
                   "\nelse: time.sleep(10)" % str(marker))
        with patch.dict(verification.PROGRAMS, json=command):
            got = verification.execute(dict(self.spec, seconds=1), b"{}")
        self.assertEqual(got["outcome"], "timeout")
        import time
        time.sleep(.5)
        self.assertFalse(marker.exists())

    def test_plan_guard(self):
        import shutil
        shutil.rmtree(self.base)
        (self.rootdir / "plan.md").unlink()
        self.task_id = "000-plan"
        self.base = Path(self.task_path()).parent
        self.task(reviewers=self.roles, type="planner", max_rounds=1)
        self.folder = self.base / "attempts/01/rounds/01"
        self.write(self.rootdir / "job.md", self.start.replace("004-x", "000-plan")
                   .replace("plan_imported: true", "plan_imported: false"))
        self.report()
        self.book()
        a, b = [self.review(r["name"], True) for r in self.roles]
        self.book()
        self.write(self.folder / "decision.md", support.document(dict(status="complete",
            decision="proceed", duplicate_links=[dict(left=a, right=b, reason="same API")],
            rulings=[dict(finding=a, action="carry", reason="later")])))
        self.book()
        self.assertFalse((self.rootdir / "plan.md").exists())
        self.assertEqual(frontmatter.parse_document((self.rootdir / "job.md").read_bytes())
                         ["status"], "halted")
        self.assertEqual(len(list(self.folder.glob("decision.brief.superseded-*"))), 1)

    def test_concurrent_briefs(self):
        cmd = [support.LAUNCHER, "book", "--job", self.job, "--data-root", self.root,
               "--orchestrator", "claude"]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as first:
            second = subprocess.check_output(cmd)
            self.assertEqual(first.communicate()[0], second)
        path = self.rootdir / json.loads(second)[0]
        path.write_text(path.read_text() + "unrelated")
        self.book(fail=True)
        self.assertTrue(path.read_text().endswith("unrelated"))

    def test_cli_without_success(self):
        self.task(reviewers=self.roles, launch="cli")
        self.report()
        self.book(fail=True)
        self.assertFalse((self.folder / "reviews").exists())


    def test_review_snapshot(self):
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security")
        self.write(self.folder / "work.md", support.document(self.work, "altered"))
        self.book(fail=True)
        self.assertFalse((self.base / "record.md").exists())

    def test_recover_halting_output(self):
        self.report()
        self.write(self.folder / "work.md", support.document(dict(status="halt",
                   halt_reason="needs-human", checks=[])))
        state = frontmatter.parse_document((self.rootdir / "job.md").read_bytes())
        brief, = state["prepared"]
        suffix = ".superseded-halt-20260101-010101"
        state.update(archiving=[[brief, suffix]], status="halted",
                     halt=dict(task=self.task_id, reason="needs-human",
                               superseded=[brief[:-3] + suffix + ".md"]))
        self.write(self.rootdir / "job.md", support.document(state))
        (self.folder / "work.md").rename(self.folder / ("work" + suffix + ".md"))
        self.book()
        self.assertEqual(self.book(), "halted")
        self.assertTrue((self.rootdir / (brief[:-3] + suffix + ".md")).is_file())
        self.assertFalse((self.rootdir / brief).exists())

    def test_verification_recovery(self):
        self.project(verification=[self.spec])
        self.write(self.base / "output/api.json", "{}")
        self.report()
        self.book()
        path = self.folder / "verification.json"
        first, = json.loads(path.read_text())
        path.write_text(json.dumps([dict(first, outcome="unrun", exit=None)]))
        self.book()
        self.assertEqual([r["outcome"] for r in json.loads(path.read_text())],
                         ["interrupted", "passed"])
        self.book()
        self.assertEqual(len(json.loads(path.read_text())), 2)

    def test_promotion_and_read_only(self):
        self.report()
        self.book()
        path = self.folder / "reviews/api.v1.md"
        def submit(promoted):
            self.write(path, support.document(dict(status="complete", reviewer="api.v1",
                verdict="approve", promoted=promoted), "### M1 [medium] one\n### L1 [low] two"))
        submit(["M2"])
        self.book(fail=True)
        submit(["M1"])
        self.review("security")
        self.book()
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.rootdir.rglob("*")
                    if p.is_file()}
        before = snapshot()
        self.call("audit")
        result = self.call("findings", "--task", self.task_id)
        self.assertEqual(list(result["reports"]), [str(path.relative_to(self.rootdir)) + "#M1"])
        self.assertEqual(snapshot(), before)

    def test_publish(self):
        import shutil
        shutil.rmtree(self.base)
        self.task_id = "000-plan"
        self.base = Path(self.task_path()).parent
        self.task(reviewers=self.roles, type="planner")
        self.folder = self.base / "attempts/01/rounds/01"
        self.write(self.rootdir / "job.md", self.start.replace("004-x", "000-plan")
                   .replace("plan_imported: true", "plan_imported: false"))
        self.report()
        self.book()
        for role in self.roles:
            self.review(role["name"])
        plan = support.document(dict(tasks=[dict(id="001-api")]))
        task = support.document(dict(id="001-api", type="worker", reviewers=[]))
        self.write(self.base / "output/plan.md", plan)
        self.write(self.base / "output/tasks/001-api.md", task)
        self.book(fail=True)
        dest = self.rootdir / "tasks/001-api/task.md"
        self.assertFalse(dest.exists())
        self.write(dest, task)
        (self.rootdir / "plan.md").unlink()
        self.book()
        self.assertEqual((self.rootdir / "plan.md").read_text(), plan)
        self.assertEqual(dest.read_text(), task)
        self.call("audit")
        self.assertIn("001-api", self.book()[0])




class Mixed(lifecycle_support.LifecycleCase):
    def test_mixed(self):
        root = Path(self.job)
        row = dict(id="004-x", status="running", attempt=1, round=1)
        self.write(root / "job.md", support.document(dict(status="running", plan_imported=True,
                   tasks=[row], current_task="004-x")))
        self.write(root / "plan.md", support.document(dict(tasks=[row])))
        self.task(reviewers=[dict(name=name, focus="test", type="reviewer", launch="cli")
                             for name in ["review", "peer"]])
        def step():
            result = self.launcher("book", "--job", self.job, "--data-root", self.root,
                                   "--orchestrator", "claude")
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        step()
        self.write(self.paths()["output"], support.document(dict(status="complete", checks=[])))
        paths = [str(root / p) for p in step()]
        self.scenario({name: lifecycle_support.codex_success(
            lifecycle_support.REVIEW_OK.replace("reviewer: review", "reviewer: " + name),
            write=False) for name in ("review", "peer")})
        self.assertEqual(len(paths), 2)
        launched = self.start(*paths)
        self.assertEqual(launched.returncode, 0, launched.stderr)
        self.finished(*paths)
        self.assertIn("done", step())
        self.assertEqual(self.launcher("audit", "--job", self.job).returncode, 0)
