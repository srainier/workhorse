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
