"""Exercise the read-only audit through the installed command."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ROUND = "tasks/000-plan/attempts/01/rounds/01"
BRIEF = ROUND + "/work.brief.md"
REVIEW = ROUND + "/reviews/security.md"
RECORD = "tasks/000-plan/record.md"


class AuditTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.job = """status: done
current_task: null
tasks:
  - id: 000-plan
    status: done
    attempt: 1
    round: 1"""
        self.put("job.md", self.job)
        self.put(BRIEF, """run: work
task: 000-plan
attempt: 1
round: 1
started: 2026-03-01T10:00""")
        self.record = f"""task: 000-plan
status: done
attempts: 1
rounds: 1
carried_findings:
  - {REVIEW}#M1
runs:
  - brief: {BRIEF}
    kind: work
    provider: null
    model: null
    effort: null
    launch: null
    launch_reason: null
    result: succeeded"""
        self.put(RECORD, self.record)
        self.put(REVIEW, "status: complete", "### M1 [medium] Note")

    def put(self, path, header, body=""):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"---\n{header}\n---\n{body}\n")

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*") if not p.is_symlink()}

    def audit(self, code):
        before = self.snapshot()
        result = subprocess.run([ROOT / "bin/harness-run", "audit", "--job", self.root],
                                capture_output=True, text=True)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result.stdout

    def test_combined(self):
        self.put("job.md", self.job + """
  - id: 001-missing
    status: done
  - id: 002-running
    status: running""")
        self.put(REVIEW, "status: complete", "See M1")
        result = self.audit(1)
        for path in ("job.md", "002-running", "tasks/001-missing/record.md", REVIEW + "#M1"):
            self.assertIn(path, result)

    def test_import_requires_explicit_marker(self):
        (self.root / RECORD).unlink()
        self.assertIn(RECORD, self.audit(1))
        self.put("job.md", self.job + "\nplan_imported: true")
        self.assertEqual(self.audit(0), "")

    def test_stale_round(self):
        self.put("job.md", self.job.replace("round: 1", "round: 2"))
        self.put(RECORD, self.record.replace("rounds: 1", "rounds: 2"))
        self.assertIn("latest run", self.audit(1))

    def test_inventory(self):
        self.put(BRIEF.replace("attempts/", "attempts.reset-20260101-120000/"), "bad")
        self.audit(0)
        old = BRIEF.replace(".md", ".superseded-failed-20260301-095900.md")
        (self.root / BRIEF).rename(self.root / old)
        self.assertIn(old, self.audit(1))
        self.put(RECORD, self.record.replace(BRIEF, old))
        self.assertIn("result mismatch", self.audit(1))
        self.put(RECORD, self.record.replace(BRIEF, old).replace("succeeded", "superseded-failed"))
        self.audit(0)

    def test_heading_required(self):
        for body in ("~~~md\n### M1 [medium] Sample\n~~~", "### M1 [high] Wrong",
                     "### M1 [medium] First\n### M1 [medium] Second"):
            with self.subTest(body=body):
                self.put(REVIEW, "status: complete", body)
                self.assertIn("broken finding", self.audit(1))

    def test_history_order_and_legacy_metadata(self):
        earlier = BRIEF.replace(".md", ".incomplete-20260301-0959.md")
        (self.root / earlier).write_text((self.root / BRIEF).read_text().replace("10:00", "09:59"))
        prefix, run = self.record.split("runs:\n")
        old = run.replace(BRIEF, earlier).replace("succeeded", "incomplete")
        self.put(RECORD, prefix + "runs:\n" + run + "\n" + old)
        self.assertIn("out-of-order", self.audit(1))
        self.put(RECORD, prefix + "runs:\n" + old + "\n" + run)
        self.audit(0)

    def test_symlink_and_traversal(self):
        review = self.root / REVIEW
        review.rename(self.root / "outside")
        review.symlink_to(self.root / "outside")
        self.assertIn(REVIEW, self.audit(1))
        self.put(RECORD, self.record.replace(REVIEW, "../outside"))
        self.assertIn("broken finding", self.audit(1))


class ReviewRulesTest(unittest.TestCase):
    def test_orchestrator_uses_spec_table(self):
        def rules(file):
            text = (ROOT / file).read_text()
            start = text.index("| 1 | Explicit reject")
            return text[start:text.index("outside these bounds.", start)]
        self.assertEqual(rules("docs/spec.md"), rules("orchestrator.md"))
