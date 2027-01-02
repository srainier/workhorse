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
        self.write(artifact, "{}")
        self.report()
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
            peer = "security" if role["name"] == "api.v1" else "api.v1"
            self.assertNotIn("01/reviews/" + peer + ".md", text)
            self.assertIn("changed boundaries", text)
            self.assertEqual(text.count("02/reviews/"), 1)
        self.review("api.v1", resolved=[ref])
        self.review("security")
        saved = (self.rootdir / "job.md").read_bytes()
        self.assertIn("done", self.book())
        record = self.base / "record.md"
        raw = record.read_bytes()
        self.assertEqual(len(frontmatter.parse_document(raw)["runs"]), 6)
        self.assertEqual(frontmatter.parse_document(raw)["runs"][0]["verification"][0]["outcome"],
                         "passed")
        (self.rootdir / "job.md").write_bytes(saved)
        self.book()
        self.assertEqual(record.read_bytes(), raw)
        self.assertEqual(self.call("findings", "--task", self.task_id)["reports"][ref]["state"],
                         "verified")
        self.call("audit")
        self.write(artifact, "[]")
        self.call("audit", fail=True)

    def test_links(self):
        self.owner([dict(action="defer", job=self.rootdir.name, task=self.task_id,
                                     severity="H", mode="delegate")])
        self.task(reviewers=self.roles, max_rounds=1)
        self.report()
        self.book()
        a, b = [self.review(r["name"], True) for r in self.roles]
        links = [dict(left=a, right=b, reason="same API")]
        self.review("security", True, duplicate_links=links)
        self.book(fail=True)
        self.assertEqual(self.book(), "halted")
        self.assertIn("security.brief", self.book("--resume")[0])
        self.review("security", True)
        self.assertIn("decision", self.book()[0])
        fields = dict(status="complete", decision="proceed", duplicate_links=links,
                      rulings=[dict(finding=r, action="carry", reason="supported") for r in (a, b)])
        self.write(self.folder / "decision.md", support.document(fields))
        result = self.call("findings", "--task", self.task_id)
        self.assertEqual(set(result["reports"]), {a, b})
        self.assertTrue(all(r["state"] == "open" for r in result["reports"].values()))
        self.assertEqual(result["links"], [dict(links[0], by=str(
            (self.folder / "decision.md").relative_to(self.rootdir)))])
        self.book()
        self.assertEqual(frontmatter.parse_document((self.base / "record.md").read_bytes())
                         ["carried_findings"], [a, b])
        items = self.call("project", "--show")["obligations"].values()
        self.assertEqual(sorted(item["ref"] for item in items), [a, b])
        self.assertTrue(all(item["links"] == result["links"] for item in items))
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
        self.write(self.base / "output/temp", "old")
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security", rejection="poor-attempt")
        path = self.folder / "reviews/security.md"
        path.write_text(path.read_text().replace("approve", "reject"))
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
        self.owner([dict(action="defer", job=self.rootdir.name, task=self.task_id,
                                     severity="M", mode="delegate")])
        self.report()
        self.book()
        path = self.folder / "reviews/api.v1.md"
        def submit(promoted):
            self.write(path, support.document(dict(status="complete", reviewer="api.v1",
                verdict="approve", promoted=promoted), "### M1 [medium] one\n### L1 [low] two"))
        submit(["M2"])
        self.review("security")
        self.book(fail=True)
        self.assertIn("api.v1.brief", self.book("--resume")[0])
        submit(["M1"])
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
        plan = support.document(dict(tasks=[dict(id="001-api")]))
        task = support.document(dict(id="001-api", type="worker", reviewers=[]))
        self.write(self.base / "output/plan.md", plan)
        self.write(self.base / "output/tasks/001-api.md", task)
        self.book()
        for role in self.roles:
            self.review(role["name"])
        self.book(fail=True)
        dest = self.rootdir / "tasks/001-api/task.md"
        self.assertFalse(dest.exists())
        self.write(dest, task)
        (self.rootdir / "plan.md").unlink()
        self.assertEqual(self.book(), "halted")
        self.book("--resume")
        self.assertEqual((self.rootdir / "plan.md").read_text(), plan)
        self.assertEqual(dest.read_text(), task)
        self.call("audit")
        state = self.state()
        state["tasks"] = state["tasks"][:1]
        self.write(self.rootdir / "job.md", support.document(state))
        self.assertIn("restored", self.book())
        self.assertIn("done", self.book())
        self.call("audit")
        self.assertIn("001-api", self.book()[0])




    def state(self):
        return frontmatter.parse_document((self.rootdir / "job.md").read_bytes())

    def test_required_revision_then_halt(self):
        self.project(verification=[self.spec])
        self.task(reviewers=self.roles, max_rounds=2)
        self.report()
        self.assertIn("revise", self.book())
        self.folder = self.folder.parent / "02"
        self.write(self.base / "output/api.json", "bad")
        self.report()
        self.assertIn("halt", self.book())
        log = self.folder / "verification.json"
        saved = log.read_bytes()
        self.assertEqual(json.loads(saved)[0]["outcome"], "failed")
        self.assertEqual(self.state()["halt"]["reason"], "blocked")
        self.assertEqual(self.book(), "halted")
        self.assertIn("halt", self.book("--resume"))
        self.assertEqual(log.read_bytes(), saved)
        self.task(reviewers=self.roles, max_rounds=3)
        self.assertIn("revise", self.book("--resume"))
        self.folder = self.folder.parent / "03"
        self.write(self.base / "output/api.json", "{}")
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security")
        self.assertIn("done", self.book())
        self.call("audit")

    def test_finish_failure(self):
        self.project(verification=[dict(self.spec, phases=["finish"])])
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security")
        self.assertIn("revise", self.book())
        self.assertFalse((self.base / "record.md").exists())

    def test_bad_review_reissue(self):
        self.report()
        self.book()
        self.review("api.v1", True)
        path = self.folder / "reviews/api.v1.md"
        path.write_text(path.read_text().replace('"high": 1', '"high": 0'))
        self.review("security")
        self.book("--ambiguous", fail=True)
        self.assertEqual(self.state()["status"], "halted")
        self.assertFalse(path.exists())
        self.roles[0]["model"] = "opus"
        self.task(reviewers=self.roles)
        again, = self.book("--resume")
        self.assertIn("api.v1", again)
        self.assertEqual(frontmatter.parse_document((self.rootdir / again).read_bytes())["model"], "opus")
        self.review("api.v1")
        self.assertIn("done", self.book())
        self.call("audit")

    def test_group_preflight(self):
        self.roles[1]["type"] = "unknown-role"
        self.task(reviewers=self.roles)
        self.report()
        self.book(fail=True)
        self.assertEqual(self.state()["status"], "halted")
        self.assertFalse((self.folder / "reviews/api.v1.brief.md").exists())

    def test_mixed_halt(self):
        self.report()
        self.book()
        self.write(self.folder / "reviews/security.md", support.document(
            dict(status="halt", halt_reason="needs-human")))
        self.assertEqual(self.book(), "wait")
        self.write(self.folder / "reviews/api.v1.md", support.document(dict(status="invalid")))
        self.book()
        halt = self.state()["halt"]
        self.assertEqual(halt["category"], "invalid-output")
        self.assertEqual(len(halt["superseded"]), 2)
        self.assertIn("api.v1", halt["superseded"][0])

    def test_native_interrupt_plus_halt(self):
        self.report()
        paths = self.book()
        token = self.state()["prepared"][paths[0]]
        self.write(self.folder / "reviews/security.md", support.document(
            dict(status="halt", halt_reason="needs-human")))
        self.book("--interrupt", token)
        halt = self.state()["halt"]
        self.assertEqual(halt["reason"], "needs-human")
        self.assertEqual(len(halt["superseded"]), 1)
        self.assertTrue((self.rootdir / paths[0]).exists())

    def test_no_status_and_incomplete_halt(self):
        self.report()
        self.write(self.folder / "work.md", "partial")
        self.book()
        self.assertEqual(self.state()["status"], "running")
        self.book()
        self.write(self.folder / "work.md", support.document(dict(status="halt",
                                                               halt_reason="needs-human")))
        self.book()
        self.assertEqual(self.state()["halt"]["reason"], "needs-human")

    def test_duplicate_edges_and_omitted_disposition(self):
        self.report()
        self.book()
        a, b = [self.review(r["name"], True) for r in self.roles]
        self.book()
        self.folder = self.folder.parent / "02"
        self.report()
        self.book()
        links = [dict(left=a, right=b, reason="same boundary")]
        self.review("api.v1", duplicate_links=links, resolved=[a])
        self.review("security", duplicate_links=links)
        self.assertEqual(len(self.call("findings", "--task", self.task_id)["links"]), 1)
        self.book()
        self.assertEqual(self.state()["status"], "halted")
        again, = self.book("--resume")
        self.assertIn("security", again)
        self.review("security", duplicate_links=links, resolved=[b])
        self.assertIn("done", self.book())
        self.call("audit")

    def test_switch_orchestrator(self):
        self.report()
        self.book()
        self.review("api.v1", True)
        self.review("security")
        self.book()
        self.folder = self.folder.parent / "02"
        def codex():
            return self.call("book", "--orchestrator", "codex")
        codex()
        self.write(self.folder / "work.md", support.document(self.work))
        for path in codex():
            self.assertEqual(frontmatter.parse_document((self.rootdir / path).read_bytes())
                             ["provider"], "codex")

    def test_review_input_binding(self):
        self.report()
        self.write(self.base / "output/artifact.txt", "before")
        self.book()
        self.review("api.v1")
        self.review("security")
        self.write(self.base / "output/artifact.txt", "after")
        self.book(fail=True)
        self.assertEqual(self.state()["status"], "halted")
        self.write(self.base / "output/artifact.txt", "before")
        self.task(reviewers=self.roles, outputs=["new"])
        self.book("--resume", fail=True)
        self.assertFalse((self.base / "record.md").exists())

    def test_no_reviewer_failed_claim(self):
        self.task(reviewers=[])
        self.work["checks"] = [dict(command="test", revision="unknown", outcome="failed",
                                    evidence="work.md")]
        self.report()
        self.assertIn("decision", self.book()[0])

    def test_two_link_and_prepared_recovery(self):
        path = self.rootdir / self.book()[0]
        temp = path.with_name(".work.brief.md.tmp-0123456789ab")
        import os
        os.link(path, temp)
        self.book()
        self.assertFalse(temp.exists())
        path.unlink()
        self.book(fail=True)
        self.assertFalse(path.exists())

    def test_usage_dispatch(self):
        path = self.book()[0]
        launch = self.call("timing", "launch", "--source", "native", "--brief", path)
        self.assertEqual(launch["identity"], self.state()["prepared"][path])
        self.call("timing", "interrupt", "--run", launch["run"])
        self.book("--interrupt", launch["identity"])
        self.book()
        def merge(rows, fail=False):
            self.write(Path(self.root) / "usage-input", json.dumps(rows))
            return self.call("import-usage", "--source", "usage-input", fail=fail)
        self.assertEqual(merge([])["unknown"], 2)
        cost = dict(amount="0.1", currency="USD", kind="estimated", basis="v1")
        row = dict(job="demo/" + self.rootdir.name, run=launch["run"], brief=path,
                   source="export", provider="claude", tokens={"input": 5}, cost=cost)
        self.assertEqual(merge([row])["unknown"], 1)
        reported = dict(row, source="invoice", cost=dict(cost, amount="0.10", kind="reported"))
        result = merge([reported, row])
        self.assertIn("superseded", result["paths"][launch["identity"]])
        ledger = json.loads((self.rootdir / "usage.json").read_text())
        self.assertEqual(ledger[launch["identity"]]["cost"]["kind"], "reported")
        merge([dict(row, cost=dict(cost, basis="prompt " * 2000))], fail=True)
        self.call("audit")

    def test_reset_generation(self):
        self.report()
        self.book()
        self.review("api.v1", True)
        self.review("security")
        self.book()
        state = self.state()
        state["tasks"][0]["status"] = "pending"
        self.write(self.rootdir / "job.md", support.document(state))
        self.assertIn("reset", self.book())
        archive, = self.call("findings", "--task", self.task_id)["archives"].values()
        self.assertEqual(len(archive["reports"]), 1)
        self.assertIn("/01/rounds/01/", self.book()[0])

    def test_trusted_suite(self):
        from unittest.mock import patch
        import io
        from harness_run import cli
        self.project(verification=[dict(self.spec, kind="suite")])
        self.write(self.base / "output/api.json", '{"units":"ms","time":2}')
        self.report()
        tests = """import unittest, sys, json
obj = json.load(sys.stdin)
class Contract(unittest.TestCase):
    def test_units(self): self.assertEqual(obj['units'], 'ms')
    def test_value(self): self.assertGreater(obj['time'], 0)
unittest.main()
"""
        with patch.object(verification, "suite", return_value=tests):
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(cli.main(["book", "--job", self.job, "--data-root", self.root,
                                       "--orchestrator", "claude"], out, err), 0, err.getvalue())
            self.assertEqual(len(json.loads(out.getvalue())), 2)
        row, = json.loads((self.folder / "verification.json").read_text())
        self.assertEqual(row["outcome"], "passed")
        self.assertTrue(row["suite_sha256"])
        self.assertEqual(verification.execute(self.spec, b'{"x":1,"x":2}')["outcome"], "failed")
        self.assertEqual(verification.execute(self.spec, b'NaN')["outcome"], "failed")


    def test_pending_dependencies(self):
        self.task(reviewers=self.roles, depends_on=["001-before"])
        self.write(self.rootdir / "job.md", support.document(dict(status="running",
                   current_task=None, tasks=[dict(id=self.task_id, status="pending")])))
        self.book(fail=True)
        self.assertEqual(self.state()["status"], "halted")
        self.assertFalse(self.folder.exists())

    def test_limit_rejection(self):
        self.project(defaults={"max_attempts": 1})
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security", rejection="poor-attempt")
        path = self.folder / "reviews/security.md"
        path.write_text(path.read_text().replace("approve", "reject"))
        self.assertIn("rejected", self.book())
        halt = self.state()["halt"]
        self.assertEqual(halt["reason"], "attempts-exhausted")
        self.assertTrue(halt["detail"].endswith("security.md"))
        self.book("--resume")
        self.assertEqual(self.state()["halt"], halt)
        self.call("audit")

    def test_retry_crash(self):
        from unittest.mock import patch
        from harness_run import book, cli
        import io
        self.project(verification=[self.spec])
        self.write(self.base / "output/api.json", "{}")
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security", rejection="poor-attempt")
        path = self.folder / "reviews/security.md"
        path.write_text(path.read_text().replace("approve", "reject"))
        original = book.Book.save
        def crash(obj, action):
            if action.startswith("retry "):
                raise SystemExit(1)
            return original(obj, action)
        with patch.object(book.Book, "save", crash), self.assertRaises(SystemExit):
            cli.main(["book", "--job", self.job, "--data-root", self.root,
                      "--orchestrator", "claude"], io.StringIO(), io.StringIO())
        self.assertTrue((self.base / "attempts/01/rejected-output/api.json").exists())
        self.assertIn("retry", self.book())
        self.assertIn("attempts/02", self.book()[0])
        self.assertEqual(len(json.loads((self.folder / "verification.json").read_text())), 1)

    def test_conflict_and_tampering(self):
        self.report()
        self.book()
        self.review("api.v1")
        self.review("security")
        record = self.base / "record.md"
        self.write(record, support.document(dict(finished="other")))
        self.book(fail=True)
        self.assertEqual(record.read_text(), support.document(dict(finished="other")))
        record.rename(self.base / "unrelated.md")
        self.book("--resume")
        self.call("audit")
        path = self.folder / "reviews/security.md"
        path.write_text(path.read_text() + "changed")
        self.call("audit", fail=True)

    def test_disallowed_links_and_resolution(self):
        self.report()
        self.book()
        a = self.review("api.v1", True)
        b = self.review("security", True)
        self.book()
        self.folder = self.folder.parent / "02"
        self.report()
        self.book()
        self.review("security")
        c = str((self.folder / "reviews/api.v1.md").relative_to(self.rootdir)) + "#H1"
        for extra in (dict(resolved=[b]), dict(resolved=[c]), dict(resolved=[a, a]),
                      dict(duplicate_links=[dict(left=a, right=a, reason="self")])):
            self.review("api.v1", **extra)
            self.call("findings", "--task", self.task_id, fail=True)
        self.review("api.v1", True)
        self.review("security", resolved=[b])
        self.book()
        links = [dict(left=x, right=y, reason="same API") for x, y in ((a,b),(b,c),(c,a))]
        self.write(self.folder / "decision.md", support.document(dict(
            status="complete", decision="revise", recurrence="same API", duplicate_links=links)))
        self.call("findings", "--task", self.task_id, fail=True)

    def test_dismissal_and_inventory(self):
        self.report()
        self.book()
        a = self.review("api.v1", True)
        decision = self.folder / "decision.md"
        brief = decision.with_suffix(".brief.md")
        self.write(brief, support.document(dict(run="decide", task=self.task_id, attempt=1,
                   round=1, started="2026-01-01T01:01")))
        self.write(decision, support.document(dict(status="complete", decision="proceed",
                                                      dismissed_findings=[a])))
        self.call("findings", "--task", self.task_id, fail=True)
        self.review("security")
        self.call("findings", "--task", self.task_id, fail=True)
        self.write(decision, support.document(dict(status="complete", decision="halt",
                   halt_reason="needs-human", dismissed_findings=[a])))
        self.assertEqual(self.call("findings", "--task", self.task_id)["reports"][a]["state"], "open")

    def test_historical_evidence(self):
        self.work["checks"] = [dict(command="test", outcome="passed", revision="unknown",
                                    evidence="output/log.txt")]
        self.write(self.base / "output/log.txt", "ok")
        self.report()
        self.book()
        a = self.review("api.v1", True)
        self.review("security")
        self.book()
        self.folder = self.folder.parent / "02"
        self.work["checks"] = []
        self.report()
        (self.base / "output/log.txt").unlink()
        self.book()
        self.review("api.v1", resolved=[a])
        self.review("security")
        self.book()
        self.call("audit")

    def test_stale_digest(self):
        self.work["checks"] = [dict(command="test", outcome="passed", revision="sha256:"+"f"*64,
                                    evidence="output/log.txt")]
        self.write(self.base / "output/log.txt", "ok")
        self.report()
        self.book(fail=True)
        self.assertEqual(self.state()["status"], "halted")
        self.assertIn("work.brief", self.book("--resume")[0])

    def test_timing_during_check_and_dead_parent(self):
        import sys
        import time
        import uuid
        lock = uuid.uuid4().hex
        self.project(verification=[dict(self.spec, kind="suite", lock=lock, seconds=10)])
        self.write(self.base / "output/api.json", "{}")
        self.report()
        gate = Path(self.tmp) / "ready"
        leaked = Path(self.tmp) / "leaked"
        program = ("import time,os,sys\n"
                   "open(%r,'w').close()\ntime.sleep(3)\nopen(%r,'w').close()" %
                   (str(gate), str(leaked)))
        code = """import sys
sys.path.insert(0, %r)
from harness_run import cli, verification
verification.suite = lambda name: %r
sys.exit(cli.main(sys.argv[1:]))
""" % (support.REPO + "/lib", program)
        with subprocess.Popen([sys.executable, "-B", "-c", code, "book", "--job", self.job,
                               "--data-root", self.root, "--orchestrator", "claude"]) as owner:
            for _ in range(250):
                if gate.exists():
                    break
                time.sleep(.02)
            self.assertTrue(gate.exists())
            self.call("timing", "show")
            owner.kill()
            owner.wait()
        result = verification.execute(dict(self.spec, wait=1, lock=lock), b"{}")
        self.assertEqual(result["outcome"], "passed")
        time.sleep(3)
        self.assertFalse(leaked.exists())
        self.assertIn("revise", self.book())
        history = json.loads((self.folder / "verification.json").read_text())
        self.assertEqual([r["outcome"] for r in history], ["interrupted", "blocked"])



    def test_suite_queue(self):
        import sys
        import uuid
        spec = dict(self.spec, kind="suite", lock=uuid.uuid4().hex, wait=5, seconds=5)
        gate = Path(self.tmp) / "gate"
        sentinel = Path(self.tmp) / "in-use"
        program = """import os, sys, time
handle = open(%r, 'x')
print('entered', flush=True)
if sys.stdin.read() == 'first':
    while not os.path.exists(%r):
        time.sleep(.01)
handle.close()
os.unlink(%r)
""" % (str(sentinel), str(gate), str(sentinel))
        code = """import sys, json
sys.path.insert(0, %r)
from harness_run import verification as v
v.subprocess.DEVNULL = None
original = v.fcntl.flock
def acquire(*args):
    try:
        return original(*args)
    except BlockingIOError:
        print('waiting',flush=True)
        v.fcntl.flock = original
        raise
v.fcntl.flock = acquire
print(json.dumps(v.execute(%r, sys.argv[1].encode(), %r)))
""" % (support.REPO + "/lib", spec, program)
        def worker(label):
            return subprocess.Popen([sys.executable, "-B", "-c", code, label],
                                    text=True, stdout=subprocess.PIPE)
        with worker("first") as first:
            self.assertEqual(first.stdout.readline().strip(), "entered")
            with worker("second") as second:
                try:
                    self.assertEqual(second.stdout.readline().strip(), "waiting")
                finally:
                    gate.touch()
                self.assertEqual(second.stdout.readline().strip(), "entered")
                result = json.loads(second.stdout.readline())
                self.assertEqual(result["outcome"], "passed")
                self.assertGreater(result["wait_ms"], 0)
            self.assertEqual(json.loads(first.stdout.readline())["outcome"], "passed")

    def test_workspace_checks_and_forbidden_characters(self):
        from harness_run.evidence import checks, HarnessError
        row = dict(command="make test", outcome="passed", evidence="work.md", revision="unknown")
        self.assertEqual(len(checks(dict(checks=[dict(row, workspace="api"),
                                                  dict(row, workspace="web")]))), 2)
        for bad in ("\u2028", "\x7f"):
            with self.assertRaises(HarnessError):
                checks(dict(checks=[dict(row, command="test" + bad)]))



class Mixed(lifecycle_support.LifecycleCase):
    def test_mixed(self):
        root = Path(self.job)
        row = dict(id="004-x", status="running", attempt=1, round=1)
        self.write(root / "job.md", support.document(dict(status="running", plan_imported=True,
                   tasks=[row], current_task="004-x")))
        self.write(root / "plan.md", support.document(dict(tasks=[row])))
        self.task(reviewers=[dict(name=name, focus="test", type="reviewer", launch="cli")
                             for name in ["review", "peer.v2"]])
        def step():
            result = self.launcher("book", "--job", self.job, "--data-root", self.root,
                                   "--orchestrator", "claude")
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        step()
        self.write(self.paths()["output"], support.document(dict(status="complete", checks=[])))
        paths = [str(root / p) for p in step()]
        self.scenario({name: [{"wait_for": self.sig("release")}] + lifecycle_support.codex_success(
            lifecycle_support.REVIEW_OK.replace("reviewer: review", "reviewer: " + name),
            write=False) for name in ("review", "peer.v2")})
        self.assertEqual(len(paths), 2)
        launched = self.start(*paths)
        self.assertEqual(launched.returncode, 0, launched.stderr)
        self.assertEqual(step(), "wait")
        self.go("release")
        self.finished(*paths)
        self.assertIn("done", step())
        self.assertEqual(self.launcher("audit", "--job", self.job).returncode, 0)
