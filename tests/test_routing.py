"""Run the review table through the same launcher entry as the orchestrator."""
import io
from pathlib import Path
import unittest

import support
from harness_run import cli


class ReviewRouteTest(unittest.TestCase):
    def route(self, number, limit, flags):
        out = io.StringIO()
        args = ["review-route", "--round", str(number), "--max-rounds", str(limit)]
        self.assertEqual(cli.main(args + flags.split(), out=out), 0)
        return out.getvalue().strip()

    def test_first_round(self):
        self.assertEqual(self.route(1, 3, "--high"), "revise")
        self.assertEqual(self.route(1, 3, "--high --flagged"), "decide")
        self.assertEqual(self.route(1, 3, "--ambiguous"), "decide")
        self.assertEqual(self.route(1, 3, "--ambiguous --rejection blocked"), "reject")

    def test_recurring_critical(self):
        self.assertEqual(self.route(2, 3, "--critical"), "decide")
        self.assertEqual(self.route(2, 3, "--critical --decision proceed"), "supersede")
        self.assertEqual(self.route(2, 3, "--critical --decision revise"), "revise")
        for decision in ("reject", "halt"):
            self.assertEqual(self.route(2, 3, "--critical --decision " + decision), decision)
        role = (Path(support.REPO) / "types/decider.md").read_text()
        self.assertIn("general remedy and regression cases", role)

    def test_limit_and_resume(self):
        self.assertEqual(self.route(1, 1, "--high"), "decide")
        self.assertEqual(self.route(1, 1, "--high --decision proceed"), "supersede")
        self.assertEqual(self.route(1, 1, "--high --decision revise"), "supersede")
        self.assertEqual(self.route(1, 1, "--plan --high --decision proceed"), "supersede")
        self.assertEqual(self.route(1, 1, "--plan --high --decision halt"), "supersede")
        self.assertEqual(self.route(1, 2, "--plan --high"), "revise")
        self.assertEqual(self.route(2, 3, "--plan --high --decision proceed"), "supersede")
        for flags in ("--plan", "--critical --high", "--ambiguous --critical"):
            self.assertEqual(self.route(1, 1, flags + " --decision proceed"), "supersede")


class VersionTest(support.RootCase):
    def test_override(self):
        for layer in ("user", "project"):
            for kind, name in (("work", "worker"), ("review", "reviewer"), ("decide", "decider")):
                with self.subTest(layer=layer, name=name):
                    path = Path(self.type(layer, name))
                    path.write_text("---\nname: " + name + "\n---\nOld rules")
                    self.assertRefused("review_rules_version", kind=kind)
                    self.type(layer, name, review_rules_version=1)
                    self.assertRefused("review_rules_version", kind=kind)
                    self.type(layer, name, review_rules_version=2)
                    self.assertRefused("review_rules_version", kind=kind)
                    self.type(layer, name, review_rules_version=3)
                    self.assertRefused("review_rules_version", kind=kind)
                    self.type(layer, name, review_rules_version=True)
                    self.assertRefused("review_rules_version", kind=kind)
                    self.type(layer, name)
                    self.resolve(kind)


class LimitTest(support.RootCase):
    def fixture(self, plan=False, number=1, reject=False):
        self.task_id = "000-plan" if plan else "001-export"
        self.task(reviewers=[{"name": "api"}, {"name": "schema"}])
        self.write(Path(self.job, "job.md"), support.document(dict(tasks=[
            dict(id=self.task_id, attempt=1, round=number, status="running")])))
        self.folder = Path(self.job, "tasks", self.task_id, "attempts/01/rounds/%02d" % number)
        self.number = number
        self.refs = []
        for name, ident, severity in [("api", "C1", "critical"), ("schema", "H1", "high")]:
            path = self.folder / "reviews" / (name + ".md")
            self.brief(path, name)
            fields = dict(status="complete", verdict="changes", reviewer=name,
                          findings={severity: 1})
            if reject and name == "api":
                fields.update(verdict="reject", rejection="blocked")
            self.write(path, support.document(fields, "### %s [%s] Bad contract" % (ident, severity)))
            self.refs.append(str(path.relative_to(self.job)) + "#" + ident)
        self.decision = self.folder / "decision.md"

    def brief(self, path, reviewer=None):
        self.write(path.with_suffix(".brief.md"), support.document(dict(
            run="review" if reviewer else "decide", reviewer=reviewer,
            attempt=1, round=self.number, task=self.task_id)))

    def route(self, *extra, limit=None):
        out, err = io.StringIO(), io.StringIO()
        args = ["review-route", "--job", self.job, "--task", self.task_id,
                "--round", str(self.number), "--max-rounds", str(limit or self.number)]
        self.assertEqual(cli.main(args + list(extra), out, err), 0, err.getvalue())
        return out.getvalue().strip()

    def decide(self, choice, rows, **more):
        self.brief(self.decision)
        fields = dict(status="complete", decision=choice, rulings=rows, **more)
        self.write(self.decision, support.document(fields))
        return self.route()

    def rows(self, action):
        return [dict(finding=ref, action=action, reason="Fallback still supports v1")
                for ref in self.refs]

    def test_mixed_rulings(self):
        self.fixture()
        self.assertEqual(self.route(), "decide")
        rows = self.rows("carry")
        rows[0].update(action="dismiss", counterevidence="parser.py:16")
        dismissed = dict(dismissed_findings=self.refs[:1])
        self.assertEqual(self.decide("proceed", rows, **dismissed), "proceed")
        for bad in (rows[:1], rows * 2, rows[::-1] + rows[:1],
                    [rows[0], dict(rows[1], action="reject")],
                    [rows[0], dict(rows[1], finding="other#H1")],
                    [rows[0], dict(rows[1], reason="\u200b.")]):
            self.assertEqual(self.decide("proceed", bad, **dismissed), "supersede")
        for ids in ([], self.refs, self.refs[:1] * 2):
            self.assertEqual(self.decide("proceed", rows, dismissed_findings=ids), "supersede")
        self.fixture(number=2)
        self.assertEqual(self.decide("proceed", self.rows("carry")), "supersede")
        self.assertEqual(self.decide("proceed", self.rows("carry"),
                                     recurrence="Repeated schema mismatch"), "proceed")

    def test_plan_restore_and_resume(self):
        self.fixture(plan=True)
        self.assertEqual(self.decide("proceed", self.rows("carry")), "supersede")
        self.assertEqual(self.route("--recorded-plan"), "restore")
        self.assertEqual(self.route(limit=2), "revise")
        rows = self.rows("dismiss")
        self.assertEqual(self.decide("proceed", rows, dismissed_findings=self.refs), "supersede")
        for row in rows:
            row.update(counterevidence="parser.py:16")
        self.assertEqual(self.decide("proceed", rows, dismissed_findings=self.refs), "proceed")
        (self.folder / "reviews/api.md").unlink()
        self.assertEqual(self.route(), "review")
        self.assertEqual(self.route("--recorded-plan"), "restore")

    def test_recheck_partial_publication(self):
        self.fixture(plan=True)
        for name in ("api", "schema"):
            self.write(self.folder / "reviews" / (name + ".md"), support.document(
                dict(status="complete", verdict="approve", findings={})))
        draft = Path(self.job, "tasks/000-plan/output")
        plan = support.document(dict(tasks=[dict(id="004-x")]))
        task = Path(self.job, "tasks/004-x/task.md").read_text()
        self.write(draft / "plan.md", plan)
        self.write(draft / "tasks/004-x.md", task)
        self.assertEqual(self.route("--recorded-plan"), "proceed")
        for path, data in (("plan.md", plan), ("tasks/004-x/task.md", task)):
            target = Path(self.job, path)
            self.write(target, data + "old")
            err = io.StringIO()
            code = cli.main(["review-route", "--job", self.job, "--task", self.task_id,
                             "--round", "1", "--max-rounds", "1", "--recorded-plan"],
                            io.StringIO(), err)
            self.assertEqual(code, 1)
            self.assertIn("stale publication copy", err.getvalue())
            self.write(target, data)
            self.assertEqual(self.route("--recorded-plan"), "proceed")

    def test_limit_halt_coverage(self):
        for plan in (False, True):
            self.fixture(plan)
            rows = self.rows("halt")
            self.assertEqual(self.decide("halt", rows, halt_reason="needs-human"), "halt")
            self.assertEqual(self.decide("halt", rows[:1], halt_reason="plan-flaw"), "supersede")
            self.assertEqual(self.decide("halt", rows, halt_reason="plan-flaw"), "halt")

    def test_binding_rejection(self):
        self.fixture(reject=True)
        self.assertEqual(self.route(), "decide")
        rows = self.rows("reject")
        self.assertEqual(self.decide("reject", rows, rejection="blocked"), "reject")
        self.assertEqual(self.decide("reject", rows, rejection="poor-attempt"), "supersede")
        self.assertEqual(self.decide("proceed", self.rows("carry")), "supersede")

    def test_reported_contract_conflict(self):
        self.fixture(plan=True)
        review = self.folder / "reviews/api.md"
        report = "### C1 [critical] Loader expects CSV dollars but export writes JSON cents"
        review.write_text(support.document(dict(status="complete", verdict="changes",
                          findings=dict(critical=1)), report))
        clean = support.document(dict(status="complete", verdict="approve", findings={}))
        (self.folder / "reviews/schema.md").write_text(clean)
        self.assertEqual(self.route(), "decide")
        self.assertEqual(self.route(limit=2), "revise")
        review.write_text(clean)
        self.assertEqual(self.route(), "proceed")


class PlanningTest(support.RootCase):
    def test_selected_planning_roles(self):
        self.task_id = "000-plan"
        self.task(type="planner", reviewer={"type": "plan-reviewer"})
        for layer in ("user", "project"):
            for kind, role in (("work", "planner"), ("review", "plan-reviewer")):
                self.type(layer, role, review_rules_version=1)
                self.assertRefused("review_rules_version", kind=kind)
                self.type(layer, role)
                self.assertIn(role + ".md", self.resolve(kind).type_file)

    def test_planning_and_observation_instructions(self):
        root = Path(support.REPO)
        for name in ("types/planner.md", "types/plan-reviewer.md", "orchestrator.md"):
            text = (root / name).read_text()
            for requirement in ("verified", "units, field types", "overlapping edits",
                                "verify prerequisites"):
                self.assertIn(requirement, text, name)
        instructions = (root / "orchestrator.md").read_text().split("## 7. Runs")[1]
        for required in ("launch --brief", "complete --run", "interrupt --run"):
            self.assertIn(required, instructions)
