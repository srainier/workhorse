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
        self.assertEqual(self.route(1, 1, "--high --decision proceed"), "proceed")
        self.assertEqual(self.route(1, 1, "--high --decision revise"), "supersede")
        self.assertEqual(self.route(1, 1, "--plan --high --decision proceed"), "supersede")
        self.assertEqual(self.route(1, 1, "--plan --high --decision halt"), "halt")
        self.assertEqual(self.route(1, 2, "--plan --high"), "revise")
        self.assertEqual(self.route(2, 3, "--plan --high --decision proceed"), "supersede")
        self.assertEqual(self.route(2, 3, "--plan --ambiguous --decision proceed"), "proceed")


class VersionTest(support.RootCase):
    def test_override(self):
        for layer in ("user", "project"):
            for kind, name in (("work", "worker"), ("review", "reviewer"), ("decide", "decider")):
                with self.subTest(layer=layer, name=name):
                    path = Path(self.type(layer, name))
                    path.write_text("---\nname: " + name + "\n---\nOld rules")
                    self.assertRefused("review_rules_version", kind=kind)
                    self.type(layer, name, review_rules_version=True)
                    self.assertRefused("review_rules_version", kind=kind)
                    self.type(layer, name)
                    self.resolve(kind)


class LimitTest(unittest.TestCase):
    critical = "tasks/000-plan/attempts/01/rounds/01/reviews/api.md#C1"
    high = "tasks/000-plan/attempts/01/rounds/01/reviews/api.md#H1"

    def route(self, flags, rows, dismissed=(), number=1, recurrence=""):
        import json
        evidence = dict(ids=[self.critical, self.high], rows=rows,
                        dismissed=dismissed, recurrence=recurrence)
        out = io.StringIO()
        args = ["review-route", "--critical", "--high", "--round", str(number),
                "--max-rounds", str(number), "--evidence", json.dumps(evidence)]
        self.assertEqual(cli.main(args + flags.split(), out=out), 0)
        return out.getvalue().strip()

    def test_mixed_rulings(self):
        rows = [[self.critical, "dismiss", "Producer already writes v2 per schema.json"],
                [self.high, "carry", "Fallback supported until migration"]]
        self.assertEqual(self.route("", []), "decide")
        flags = "--decision proceed"
        for bad in (rows[:1], rows * 2, rows[:1] + [[self.high, "carry", " "]]):
            self.assertEqual(self.route(flags, bad, [self.critical]), "supersede")
        self.assertEqual(self.route(flags, rows, [self.critical]), "proceed")
        self.assertEqual(self.route(flags, rows, [self.critical], 2), "supersede")
        self.assertEqual(self.route(flags, rows, [self.critical], 2, "Same schema"), "proceed")
        flags += " --plan"
        self.assertEqual(self.route(flags, rows, [self.critical]), "supersede")
        self.assertEqual(self.route(flags + " --recorded-plan", rows, [self.critical]), "restore")
        rows[1][1] = "dismiss"
        self.assertEqual(self.route(flags, rows, [self.critical]), "supersede")
        rows[1][2] = "Consumer accepts both versions in parse.py"
        self.assertEqual(self.route(flags, rows, [self.critical, self.high]), "proceed")

    def test_limit_halt_coverage(self):
        rows = [[ref, "halt", "Owner must extend budget"] for ref in (self.high, self.critical)]
        self.assertEqual(self.route("--decision halt", rows), "supersede")
        self.assertEqual(self.route("--plan --decision halt", rows), "halt")
        self.assertEqual(self.route("--plan --decision halt", rows[:1]), "supersede")

    def test_binding_rejection(self):
        flags = "--rejection blocked"
        self.assertEqual(self.route(flags, []), "decide")
        rows = [[ref, "reject", "No migration API"] for ref in (self.high, self.critical)]
        self.assertEqual(self.route(flags + " --decision reject", rows), "reject")
        self.assertEqual(self.route(flags + " --decision proceed", rows), "supersede")


class PlanningTest(support.RootCase):
    def test_selected_planning_roles(self):
        self.task_id = "000-plan"
        self.task(type="planner", reviewer={"type": "plan-reviewer"})
        for layer in ("user", "project"):
            for kind, role in (("work", "planner"), ("review", "plan-reviewer")):
                self.type(layer, role, review_rules_version=0)
                self.assertRefused("review_rules_version", kind=kind)
                self.type(layer, role)
                self.assertIn(role + ".md", self.resolve(kind).type_file)

    def test_reported_contract_conflict(self):
        from harness_run.audit import finding_ids
        sample = (Path(support.REPO) / "docs/planning-acceptance.md").read_text()
        ids = finding_ids(support.document({"status": "complete"}, sample))
        self.assertEqual(dict(ids), {"C1": 1})
        flags = "--plan --critical"
        route = ReviewRouteTest().route
        self.assertEqual(route(1, 1, flags), "decide")
        self.assertEqual(route(1, 1, flags + " --decision proceed"), "supersede")
        self.assertEqual(route(1, 1, flags + " --decision halt"), "halt")
        self.assertEqual(route(1, 2, flags), "revise")
        self.assertEqual(route(2, 2, "--plan"), "proceed")
