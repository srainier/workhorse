"""Exercise the read-only audit through the installed command."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ROUND = "tasks/000-plan/attempts/01/rounds/01"
BRIEF = ROUND + "/work.brief.md"
REVIEW = ROUND + "/reviews/security.md"
REVIEW_BRIEF = REVIEW[:-3] + ".brief.md"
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
        self.put("plan.md", "tasks: []")
        self.put(ROUND + "/work.md", "status: complete")
        self.put(REVIEW_BRIEF, """run: review
reviewer: security
task: 000-plan
attempt: 1
round: 1
started: 2026-03-01T10:01""")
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
    result: succeeded
  - brief: {REVIEW_BRIEF}
    kind: review
    reviewer: security
    result: succeeded"""
        self.put(RECORD, self.record)
        self.put(REVIEW, "status: complete\nverdict: approve", "### M1 [medium] Note")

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
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result.stdout

    def test_legacy_work_checks(self):
        self.put(ROUND + "/work.md", 'status: complete\nchecks: "make test passed"')
        self.audit(0)

    def test_combined(self):
        self.put("job.md", self.job + """
  - id: 001-missing
    status: done
  - id: 002-running
    status: running""")
        self.put(REVIEW, "status: complete\nverdict: approve", "See M1")
        result = self.audit(1)
        for path in ("job.md: 002-running unfinished in done job", "tasks/001-missing/record.md", REVIEW + "#M1"):
            self.assertIn(path, result)

    def test_import_requires_explicit_marker(self):
        (self.root / RECORD).unlink()
        self.assertIn(RECORD, self.audit(1))
        self.put("job.md", self.job + "\nplan_imported: true")
        self.assertIn("planning history conflicts", self.audit(1))
        (self.root / "tasks/000-plan/attempts").rename(self.root / "archived")
        self.assertEqual(self.audit(0), "")

    def test_stale_round(self):
        self.put("job.md", self.job.replace("round: 1", "round: 2"))
        self.put(RECORD, self.record.replace("rounds: 1", "rounds: 2"))
        self.assertIn("latest run", self.audit(1))

    def test_inventory(self):
        self.put(BRIEF.replace("attempts/", "attempts.reset-20260101-120000/"), "bad")
        self.audit(0)
        old = BRIEF.replace(".md", ".superseded-failed-20260301-095900.md")
        (self.root / old).write_text((self.root / BRIEF).read_text())
        self.assertIn("missing run " + old, self.audit(1))
        prefix, runs = self.record.split("runs:\n")
        first = runs.split("  - brief: " + REVIEW_BRIEF)[0].replace(BRIEF, old)
        record = prefix + "runs:\n" + first + runs
        self.put(RECORD, record)
        self.assertIn("result mismatch", self.audit(1))
        self.put(RECORD, record.replace("succeeded", "superseded-failed", 1))
        self.audit(0)

    def test_heading_required(self):
        for body in ("~~~md\n### M1 [medium] Sample\n~~~", "### M1 [high] Wrong",
                     "### M1 [medium] First\n### M1 [medium] Second"):
            with self.subTest(body=body):
                self.put(REVIEW, "status: complete\nverdict: approve", body)
                self.assertIn("broken finding", self.audit(1))

    def test_history_order_and_legacy_metadata(self):
        earlier = BRIEF.replace(".md", ".incomplete-20260301-0959.md")
        (self.root / earlier).write_text((self.root / BRIEF).read_text().replace("10:00", "09:59"))
        prefix, run = self.record.split("runs:\n")
        old = run.split("  - brief: " + REVIEW_BRIEF)[0].rstrip().replace(BRIEF, earlier).replace("succeeded", "incomplete")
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


    def test_missing_work_output(self):
        (self.root / ROUND / "work.md").unlink()
        self.assertIn(ROUND + "/work.md: no such file", self.audit(1))

    def test_invalid_work_output(self):
        self.put(ROUND + "/work.md", "status: halt\nhalt_reason: blocked")
        self.assertIn("halting output", self.audit(1))

    def test_missing_review_brief(self):
        (self.root / REVIEW_BRIEF).unlink()
        result = self.audit(1)
        self.assertIn(REVIEW + ": output with no corresponding brief", result)
        self.assertIn("unknown or duplicate brief " + REVIEW_BRIEF, result)
        self.assertIn("broken finding citation " + REVIEW, result)

    def test_count_mismatch(self):
        self.put(REVIEW, "status: complete\nverdict: changes\nfindings: {critical: 1}",
                 "### M1 [medium] Note")
        self.assertIn("critical count disagrees", self.audit(1))

    def test_running_task_stale(self):
        self.put("job.md", self.job.replace("done", "running").replace("null", "000-plan")
                 .replace("attempt: 1", "attempt: 3").replace("round: 1", "round: 7"))
        (self.root / RECORD).unlink()
        (self.root / "tasks/000-plan/attempts").rename(self.root / "archived")
        self.assertIn("no run briefs found", self.audit(1))

    def test_running_output_pending(self):
        self.put("job.md", self.job.replace("done", "running").replace("null", "000-plan"))
        (self.root / RECORD).unlink()
        (self.root / REVIEW).unlink()
        self.audit(0)

    def test_unlisted_task(self):
        self.put("plan.md", "tasks: [{id: 001-build}]")
        (self.root / "tasks/001-build/attempts").mkdir(parents=True)
        result = self.audit(1)
        self.assertIn("tasks/001-build: not listed", result)
        self.assertIn("plan.md: 001-build absent", result)

    def test_gaps(self):
        for segment in ("rounds", "attempts"):
            with self.subTest(segment=segment):
                self.put(BRIEF.replace(segment + "/01", segment + "/03"), "run: work")
                self.assertIn(segment + ": history gap", self.audit(1))

    def test_import_with_bad_history(self):
        self.put("job.md", self.job + "\nplan_imported: true")
        (self.root / RECORD).unlink()
        (self.root / BRIEF).write_text("corrupt")
        result = self.audit(1)
        self.assertIn("planning history conflicts", result)
        self.assertIn(RECORD + ": no such file", result)
        self.assertIn(BRIEF + ": no frontmatter", result)

    def test_open_plan(self):
        self.put(REVIEW, "status: complete\nverdict: changes", "### C1 [critical] Error")
        self.put(RECORD, self.record.replace("#M1", "#C1"))
        self.assertIn("open critical or high", self.audit(1))
        self.put(RECORD, self.record.replace("carried_findings:\n  - " + REVIEW + "#M1",
                                             "carried_findings: []"))
        result = self.audit(1)
        self.assertIn("open critical or high", result)
        self.assertIn("missing carried finding " + REVIEW + "#C1", result)

    def test_dismissed_plan_finding(self):
        self.put(REVIEW, "status: complete\nverdict: changes", "### H1 [high] Disputed")
        self.put(ROUND + "/decision.brief.md", """run: decide
task: 000-plan
attempt: 1
round: 1
started: 2026-03-01T10:03""")
        self.put(ROUND + "/decision.md", "status: complete\ndecision: proceed\n"
                 "dismissed_findings: [" + REVIEW + "#H1]", "H1 duplicates a resolved point.")
        self.put(RECORD, "task: 000-plan\nstatus: done\nattempts: 1\nrounds: 1\ncarried_findings: []")
        self.assertIn("invalid dismissal", self.audit(1))
        self.put(ROUND + "/decision.md", f"""status: complete
decision: proceed
dismissed_findings: [{REVIEW}#H1]
rulings:
  - finding: {REVIEW}#H1
    action: dismiss
    reason: Validator already rejects negatives.
    counterevidence: validate.py:23""")
        self.audit(0)
        self.put(REVIEW, "status: complete\nverdict: reject\nrejection: blocked",
                 "### H1 [high] Disputed")
        self.assertIn("final reviewer rejection", self.audit(1))

    def test_bad_review(self):
        (self.root / REVIEW).write_text("### M1 [medium] No header")
        self.assertIn("frontmatter", self.audit(1))
        self.put(REVIEW, "status: complete\nverdict: approve", "### M1 [medium] Bad\x00")
        self.assertIn("NUL byte", self.audit(1))

    def test_hidden_headings(self):
        for body in ("<!--\n### M1 [medium] Hidden\n-->",
                     "~~~\n    ~~~\n### M1 [medium] Hidden\n~~~"):
            self.put(REVIEW, "status: complete\nverdict: approve", body)
            self.assertIn("broken finding citation", self.audit(1))

    def test_unsafe_review(self):
        target = self.root / REVIEW
        target.write_bytes(b"X" * (1024 * 1024 + 1))
        self.assertIn(REVIEW + ": file is larger", self.audit(1))
        target.unlink()
        os.mkfifo(target)
        self.assertIn(REVIEW + ": not a regular file", self.audit(1))

    def test_corrupt_job_and_record(self):
        for path in ("job.md", RECORD):
            (self.root / path).write_text("bad")
        result = self.audit(1)
        for path in ("job.md", RECORD):
            self.assertIn(path + ": no frontmatter", result)

    def test_dotted_reviewer(self):
        for path in (REVIEW, REVIEW_BRIEF):
            target = self.root / path
            target.write_text(target.read_text().replace("security", "sec.v2"))
            target.rename(self.root / path.replace("security", "sec.v2"))
        self.put(RECORD, self.record.replace("security", "sec.v2"))
        self.audit(0)

    def test_legacy_record(self):
        self.put(RECORD, self.record.split("runs:")[0])
        self.audit(0)
        (self.root / BRIEF).unlink()
        self.assertIn("missing work brief", self.audit(1))

    def test_job_checks(self):
        for change, expected in (
                (self.job.replace("done", "invalid", 1), "job.md: invalid status"),
                (self.job.replace("status: done\n    attempt", "status: bad\n    attempt"),
                 "000-plan invalid status"),
                (self.job + "\nhalt: garbage", "halt details disagree"),
                (self.job.replace("done", "halted", 1), "halt details disagree"),
                (self.job.replace("null", "000-plan"), "current_task disagrees"),
                (self.job.replace("null", "001-absent"), "unknown current_task"),
                (self.job.replace("attempt: 1", "attempt: 0"), "invalid attempt"),
                (self.job.replace("round: 1", "round: true"), "invalid round")):
            with self.subTest(expected=expected):
                self.put("job.md", change)
                self.assertIn(expected, self.audit(1))

    def test_record_checks(self):
        for key in ("task", "status", "attempts", "rounds"):
            with self.subTest(key=key):
                header = self.record.splitlines()
                self.put(RECORD, "\n".join(key + ": wrong" if line.startswith(key + ":")
                                            else line for line in header))
                self.assertIn(key + " disagrees", self.audit(1))

    def test_run_fields(self):
        for key in ("kind", "reviewer", "provider", "model", "effort", "launch", "launch_reason"):
            with self.subTest(key=key):
                self.put(RECORD, self.record.replace(key + ": ", key + ": wrong # ", 1))
                self.assertIn(key + " mismatch", self.audit(1))

    def test_brief_location_and_timestamp(self):
        target = self.root / BRIEF
        original = target.read_text()
        target.write_text(original.replace("000-plan", "001-other"))
        self.assertIn("brief disagrees with location", self.audit(1))
        target.write_text(original.replace("2026-03-01T10:00", "banana"))
        self.assertIn("invalid started timestamp", self.audit(1))

    def test_cross_task_citation(self):
        self.put(RECORD, self.record.replace(REVIEW, REVIEW.replace("000-plan", "001-other")))
        self.assertIn("broken finding citation tasks/001-other", self.audit(1))


class ReviewRulesTest(unittest.TestCase):
    def test_orchestrator_uses_spec_table(self):
        def rules(file):
            text = (ROOT / file).read_text()
            start = text.index("| 1 | Explicit reject")
            return text[start:text.index("before reuse.", start)]
        self.assertEqual(rules("docs/spec.md"), rules("orchestrator.md"))
