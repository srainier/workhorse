"""Units of the lifecycle: descriptor-relative writes, output validity and capture, event
summaries and failure categories."""
import os
import shutil
import tempfile
import unittest

import lifecyclesupport as S
import support  # noqa: F401
from harness_run import events, fsafe, lifecycle, outputs
from harness_run.anchors import UsageError


class Fsafe(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="harness-fsafe-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.fd = os.open(self.dir, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)
        self.target = os.path.join(self.dir, "target")
        with open(self.target, "w") as handle:
            handle.write("target\n")

    def content(self, name):
        with open(os.path.join(self.dir, name)) as handle:
            return handle.read()

    def test_create_refuses_every_existing_entry(self):
        os.symlink(self.target, os.path.join(self.dir, "link"))
        os.symlink(os.path.join(self.dir, "missing"), os.path.join(self.dir, "dangling"))
        os.link(self.target, os.path.join(self.dir, "hard"))
        for name in ("link", "dangling", "hard", "target"):
            with self.subTest(name=name):
                with self.assertRaises(FileExistsError):
                    fsafe.write_new(self.fd, name, b"x")
        self.assertEqual(self.content("target"), "target\n")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "missing")))

    def test_replace_atomically_replaces_links_as_entries(self):
        os.symlink(self.target, os.path.join(self.dir, "status.json"))
        fsafe.replace_atomically(self.fd, "status.json", b"{}\n")
        self.assertFalse(os.path.islink(os.path.join(self.dir, "status.json")))
        self.assertEqual(self.content("status.json"), "{}\n")
        os.unlink(os.path.join(self.dir, "status.json"))
        os.link(self.target, os.path.join(self.dir, "status.json"))
        fsafe.replace_atomically(self.fd, "status.json", b"[]\n")
        self.assertEqual(self.content("target"), "target\n")
        self.assertEqual(sorted(os.listdir(self.dir)), ["status.json", "target"])

    def test_write_exclusive(self):
        fsafe.write_exclusive(self.fd, "out.md", b"one")
        with self.assertRaises(FileExistsError):
            fsafe.write_exclusive(self.fd, "out.md", b"two")
        os.symlink(self.target, os.path.join(self.dir, "linked.md"))
        with self.assertRaises(FileExistsError):
            fsafe.write_exclusive(self.fd, "linked.md", b"two")
        self.assertEqual(self.content("out.md"), "one")
        self.assertEqual(self.content("target"), "target\n")
        self.assertEqual(sorted(os.listdir(self.dir)), ["linked.md", "out.md", "target"])

    def test_rename_aside_never_replaces(self):
        os.symlink(self.target, os.path.join(self.dir, "w.md"))
        os.symlink(self.target, os.path.join(self.dir, "w.incomplete-1.md"))
        self.assertEqual(fsafe.rename_aside(self.fd, "w.md", "w.incomplete-1.md"),
                         "w.incomplete-1-2.md")
        self.assertTrue(os.path.islink(os.path.join(self.dir, "w.incomplete-1.md")))
        self.assertIsNone(fsafe.rename_aside(self.fd, "w.md", "w.incomplete-1.md"))
        self.assertEqual(self.content("target"), "target\n")

    def test_read_at(self):
        os.symlink(self.target, os.path.join(self.dir, "link"))
        os.mkfifo(os.path.join(self.dir, "fifo"))
        os.mkdir(os.path.join(self.dir, "dir"))
        self.assertEqual(fsafe.read_at(self.fd, "target", 100), (b"target\n", None))
        self.assertEqual(fsafe.read_at(self.fd, "link", 100), (None, "a symlink"))
        self.assertEqual(fsafe.read_at(self.fd, "fifo", 100), (None, "not a regular file"))
        self.assertEqual(fsafe.read_at(self.fd, "dir", 100)[0], None)
        self.assertEqual(fsafe.read_at(self.fd, "none", 100), (None, "missing"))
        self.assertEqual(fsafe.read_at(self.fd, "target", 3), (None, "larger than 3 bytes"))

    def test_open_beneath_refuses_links(self):
        os.mkdir(os.path.join(self.dir, "a"))
        os.symlink(os.path.join(self.dir, "a"), os.path.join(self.dir, "b"))
        os.close(fsafe.open_beneath(self.dir, ["a"]))
        with self.assertRaises(OSError):
            fsafe.open_beneath(self.dir, ["b"])
        with self.assertRaises(fsafe.FileError):
            fsafe.open_beneath(self.dir, [".."])


class Outputs(unittest.TestCase):
    def test_check_output(self):
        good = [
            ("work", S.WORK_OK), ("work", S.WORK_HALT), ("review", S.REVIEW_OK),
            ("decide", S.DECISION_OK),
            ("review", "---\nstatus: halt\nhalt_reason: blocked\n---\n"),
            ("decide", "---\nstatus: complete\ndecision: halt\nhalt_reason: plan-flaw\n---\n"),
        ]
        for kind, text in good:
            with self.subTest(kind=kind, text=text):
                self.assertTrue(outputs.check_output(text.encode(), kind)[0])
        bad = [
            ("work", "", "frontmatter"), ("work", "no frontmatter\n", "frontmatter"),
            ("work", " ---\nstatus: complete\n---\n", "frontmatter"),
            ("work", "---\nstatus: complete\n", "not closed"),
            ("work", "---\nstatus: [complete]\n---\n", "status"),
            ("work", "---\nstatus: halt\nhalt_reason: tired\n---\n", "halt_reason"),
            ("review", "---\nstatus: complete\n---\n", "verdict"),
            ("decide", "---\nstatus: complete\ndecision: maybe\n---\n", "decision"),
            ("decide", "---\nstatus: complete\ndecision: halt\n---\n", "halt_reason"),
            ("work", "---\nstatus: complete\nstatus: halt\n---\n", "frontmatter"),
        ]
        for kind, text, needle in bad:
            with self.subTest(kind=kind, text=text):
                ok, why = outputs.check_output(text.encode(), kind)
                self.assertFalse(ok)
                self.assertIn(needle, why)
        big = ("---\nstatus: complete\n---\n" + "x" * outputs.MAX_OUTPUT_BYTES).encode()
        self.assertFalse(outputs.check_output(big, "work")[0])

    def test_captured_text(self):
        body = "---\nstatus: complete\n---\n\n# R\n"
        for response in (body, "\n\n" + body + "\n\n", "```\n" + body + "```",
                         "```markdown\n" + body + "```\n", "\n~~~md\n" + body + "~~~\n\n",
                         "````\n" + body + "````"):
            with self.subTest(response=response):
                self.assertEqual(outputs.captured_text(response), body)
        self.assertEqual(outputs.captured_text("Sure!\n" + body), "Sure!\n" + body)
        self.assertEqual(outputs.captured_text("```\n" + body), "```\n" + body)
        self.assertEqual(outputs.captured_text("```\n" + body + "~~~"), "```\n" + body + "~~~\n")
        self.assertEqual(outputs.captured_text("   \n\n"), "")


class Stream(unittest.TestCase):
    def feed(self, provider, steps):
        stream = events.Stream(provider)
        for step in steps:
            line = step["emit"] if isinstance(step, dict) and "emit" in step else step
            stream.feed(line if isinstance(line, bytes) else
                        __import__("json").dumps(line).encode())
        return stream

    def test_clean(self):
        self.assertEqual(events.clean("a\x00b\x1b[0m\r\nc‮d e"), "a b [0m c d e")
        self.assertEqual(len(events.clean("x" * 1000)), events.MAX_SUMMARY)
        self.assertEqual(events.clean(None), "None")

    def test_claude_activity(self):
        stream = self.feed("claude", [S.c_init(), S.c_tool("Bash", command="ls -l")])
        self.assertEqual(stream.activity[1], "Bash: ls -l")
        stream.feed(b'{"type":"assistant","message":{"content":[{"type":"text","text":"Hi"}]}}')
        self.assertEqual(stream.activity[1], "says: Hi")
        stream.feed(b'{"type":"user","message":{"content":[]}}')
        self.assertEqual(stream.activity[1], "says: Hi")

    def test_codex_activity(self):
        stream = self.feed("codex", S.x_start() + [S.x_command("git diff")])
        self.assertEqual(stream.activity[1], "runs: git diff")
        stream.feed(b'{"type":"item.completed","item":{"type":"error","message":"Model metadata"}}')
        self.assertEqual(stream.activity[1], "note: Model metadata")
        self.assertFalse(stream.failure_text)

    def test_success_needs_the_final_result(self):
        self.assertTrue(self.feed("claude", [S.c_result("x")]).succeeded())
        self.assertFalse(self.feed("claude", [S.c_result("x", True)]).succeeded())
        self.assertFalse(self.feed("claude", [S.c_result("x"), S.c_text("y")]).succeeded())
        self.assertFalse(self.feed("claude", [S.c_text("y")]).succeeded())
        self.assertFalse(self.feed("claude", [{"emit": {"type": "result", "is_error": "no"}}]).succeeded())
        self.assertTrue(self.feed("codex", [S.x_error("Reconnecting... 1/5"), S.x_done()]).succeeded())
        self.assertFalse(self.feed("codex", [S.x_done(), S.x_failed("late")]).succeeded())
        self.assertFalse(self.feed("codex", [S.x_done(), S.x_message("more")]).succeeded())
        stream = self.feed("claude", [S.c_result("x")])
        stream.oversized(b'{"type":"result","is_error":false')
        self.assertFalse(stream.succeeded())

    def test_categories(self):
        cases = [
            ("claude", [S.c_error("authentication_failed", "x"), S.c_result("x", True)], "not-logged-in"),
            ("claude", [S.c_error("rate_limit", "x"), S.c_result("x", True)], "usage-limit"),
            ("claude", [S.c_result("You've hit your session limit", True)], "usage-limit"),
            ("claude", [S.c_result("x", True, api_error_status=429)], "usage-limit"),
            ("claude", [S.c_error("invalid_request", "x"), S.c_result("x", True)], "bad-request"),
            ("claude", [S.c_result("x", True, api_error_status=404)], "bad-request"),
            ("claude", [S.c_error("billing_error", "x"), S.c_result("x", True)], "crash"),
            ("claude", [], "crash"),
            ("codex", [S.x_error("401 Unauthorized"), S.x_error("401 Unauthorized")], "not-logged-in"),
            ("codex", [S.x_error("401 Unauthorized")], "crash"),
            ("codex", [S.x_failed("rateLimitExceeded")], "usage-limit"),
            ("codex", [S.x_failed("unsupported_value: minimal")], "bad-request"),
            ("codex", [S.x_failed("something else")], "crash"),
        ]
        for provider, steps, category in cases:
            with self.subTest(provider=provider, steps=steps):
                self.assertEqual(self.feed(provider, steps).classify(1, None, b"")[0], category)
        self.assertEqual(self.feed("codex", []).classify(1, None, b"You've hit your usage limit")[0],
                         "usage-limit")
        category, message = self.feed("claude", []).classify(None, 9, b"")
        self.assertEqual(category, "crash")
        self.assertIn("signal 9", message)


class Paths(unittest.TestCase):
    def test_stem_paths(self):
        self.assertEqual(lifecycle.stem_paths("/r/work.brief.md"), ("/r", "work", "work"))
        self.assertEqual(lifecycle.stem_paths("/r/decision.brief.md"), ("/r", "decision", "decide"))
        self.assertEqual(lifecycle.stem_paths("/r/reviews/sec.brief.md"),
                         ("/r/reviews", "sec", "review"))
        for bad in ("/r/work.md", "/r/other.brief.md", "/r/.brief.md"):
            with self.assertRaises(UsageError):
                lifecycle.stem_paths(bad)


class InProcess(S.LifecycleCase):
    """Failures at the moment the CLI is started, which a configured stand-in cannot cause."""

    def start_with(self, argv):
        from harness_run import anchors, launch
        real = launch.prepare
        brief = self.brief("work", "claude")

        def prepare(*args, **kwargs):
            plan = real(*args, **kwargs)
            return plan._replace(argv=argv(plan))
        self.addCleanup(setattr, lifecycle.launch, "prepare", real)
        lifecycle.launch.prepare = prepare
        args = anchors.parse_launch_args("run", ["--data-root", self.root, "--no-path-lookup",
                                                 brief])
        outcome = lifecycle.start_briefs(args, foreground=True)[0]
        return outcome, lifecycle.report(brief)

    def test_cli_gone_at_start_is_missing_binary(self):
        outcome, report = self.start_with(lambda p: [os.path.join(self.base, "gone")] + p.argv[1:])
        self.assertEqual(outcome.outcome, "started")
        self.assertEqual((report.state, report.category), ("failed", "missing-binary"))

    def test_exec_failure_is_launch_error(self):
        odd = self.write(os.path.join(self.base, "odd"), "\x00\x01")
        os.chmod(odd, 0o755)
        _, report = self.start_with(lambda p: [odd] + p.argv[1:])
        self.assertEqual((report.state, report.category), ("failed", "launch-error"))

    def test_fork_failure_is_launch_error(self):
        from harness_run import anchors
        brief = self.brief("work", "claude")
        real = lifecycle.os.fork

        def no_fork():
            raise OSError(35, "Resource temporarily unavailable")
        lifecycle.os.fork = no_fork
        try:
            args = anchors.parse_launch_args("start", ["--data-root", self.root,
                                                       "--no-path-lookup", brief])
            outcome = lifecycle.start_briefs(args)[0]
        finally:
            lifecycle.os.fork = real
        self.assertEqual(outcome.outcome, "failed")
        self.assertIn("launch-error", outcome.message)
        report = lifecycle.report(brief)
        self.assertEqual((report.state, report.category), ("failed", "launch-error"))

    def test_round_directory_swapped_during_the_checks(self):
        from harness_run import anchors, launch
        real = launch.prepare
        brief = self.brief("review", "claude")
        reviews = os.path.join(self.round_dir(), "reviews")
        moved = os.path.join(self.base, "moved-reviews")

        def prepare(*args, **kwargs):
            plan = real(*args, **kwargs)
            os.rename(reviews, moved)
            os.mkdir(reviews)
            return plan
        self.addCleanup(setattr, lifecycle.launch, "prepare", real)
        lifecycle.launch.prepare = prepare
        args = anchors.parse_launch_args("run", ["--data-root", self.root, "--no-path-lookup",
                                                 brief])
        outcome = lifecycle.start_briefs(args, foreground=True)[0]
        self.assertEqual(outcome.outcome, "refused")
        self.assertIn("was replaced while it was being checked", outcome.message)
        self.assertEqual(os.listdir(reviews), [])           # nothing in the new directory
        self.assertEqual(sorted(os.listdir(moved)), ["review.brief.md", "review.cli"])
        self.assertEqual(os.listdir(os.path.join(moved, "review.cli")), ["status.json"])
