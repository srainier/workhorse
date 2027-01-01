"""start, run, the supervisor, status and wait, with stand-in CLIs (spec sections 3.2, 8.1,
10.2, 11.1, 12; plan D7, D8). No real CLI runs."""
import json
import os
import signal
import time

import lifecyclesupport as S
from lifecyclesupport import (
    DECISION_OK, REVIEW_OK, WORK_HALT, WORK_OK, c_error, c_init, c_result, c_text, c_tool,
    x_command, x_done, x_error, x_failed, x_message, x_start,
)


class Success(S.LifecycleCase):
    def test_claude_work_run(self):
        self.scenario({"*": S.claude_success() + [{"record": self.sig("cli.json")}]})
        brief = self.brief("work", "claude")
        done = self.start(brief)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "started: %s\n" % brief)
        code, found = self.finished(brief)
        self.assertEqual(code, 0)
        self.assertEqual(found[0]["state"], "succeeded")
        self.assertEqual(found[0]["provider"], "claude")
        self.assertEqual(found[0]["category"], "null")
        self.assertEqual(found[0]["message"], "status: complete")
        cli = self.paths()["cli"]
        self.assertEqual(found[0]["log"], os.path.join(cli, "events.jsonl"))
        self.assertEqual(sorted(os.listdir(cli)), [
            "command.txt", "events.jsonl", "lock", "prompt.md", "response.md", "status.json",
            "stderr.log"])
        # The launcher never edits a run's output; `finished` is only in status.json.
        with open(self.paths()["output"]) as handle:
            self.assertEqual(handle.read(), WORK_OK)
        status = self.status_json()
        self.assertEqual(status["state"], "succeeded")
        self.assertEqual(status["exit_code"], 0)
        self.assertLessEqual(status["runner_spawn"][0], status["runner_exit"][0])
        self.assertRegex(status["finished"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertRegex(status["run_id"], r"^\d{8}-\d{6}-[0-9a-f]{8}$")
        # What the CLI got: the command in command.txt, the prompt in prompt.md.
        with open(self.sig("cli.json")) as handle:
            seen = json.load(handle)
        with open(os.path.join(cli, "command.txt")) as handle:
            command = handle.read()
        with open(os.path.join(cli, "prompt.md")) as handle:
            prompt = handle.read()
        self.assertEqual(seen["prompt"], prompt)
        self.assertIn("Read `%s`" % brief, prompt)
        self.assertIn("cwd: %s\n" % seen["cwd"], command)
        self.assertIn("argv: %s -p --output-format stream-json" % self.clis["claude"], command)
        given = dict(line[5:].split("=", 1) for line in command.splitlines()
                     if line.startswith("env: "))
        for key, value in given.items():
            self.assertEqual(seen["env"].get(key), value.strip("'"), key)
        for key in ("HARNESS_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            self.assertNotIn(key, seen["env"])
        self.assertEqual(seen["cwd"], os.path.join(self.root, "runtime", status["run_id"], "work"))
        # The CLI runs in its own process group and gets no launcher descriptor but the lock.
        self.assertEqual(seen["pid"], seen["pgid"])
        extra = {fd: path for fd, path in seen["fds"].items() if int(fd) > 2}
        # Besides the stand-in's own (its record file, the /dev/fd listing): only the lock.
        names = sorted(os.path.basename(p) for p in extra.values() if p not in ("?", self.sig("cli.json")))
        self.assertEqual(names, ["lock"], extra)
        with open(os.path.join(cli, "events.jsonl")) as handle:
            logged = [json.loads(line) for line in handle]
        self.assertEqual([e["type"] for e in logged], ["system", "assistant", "result"])
        with open(os.path.join(cli, "response.md")) as handle:
            self.assertEqual(handle.read(), WORK_OK)

    def test_claude_review_is_captured(self):
        fenced = "\n\n```markdown\n" + REVIEW_OK + "```\n\n"
        self.scenario({"*": S.claude_success(REVIEW_OK, write=False, result=fenced)})
        brief = self.brief("review", "claude")
        self.assertEqual(self.start(brief).returncode, 0)
        code, found = self.finished(brief)
        self.assertEqual((code, found[0]["state"]), (0, "succeeded"), found)
        self.assertEqual(found[0]["message"], "status: complete, verdict: approve")
        with open(self.paths("review")["output"]) as handle:
            self.assertEqual(handle.read(), REVIEW_OK)
        with open(os.path.join(self.paths("review")["cli"], "response.md")) as handle:
            self.assertEqual(handle.read(), fenced)
        st = os.lstat(self.paths("review")["output"])
        self.assertEqual(st.st_nlink, 1)
        # No temporary file is left behind.
        self.assertEqual([n for n in os.listdir(self.paths("review")["cli"]) if n.startswith(".")], [])

    def test_codex_review_from_the_o_file(self):
        self.scenario({"*": x_start() + [x_command("git diff"), {"write": ["{o}", DECISION_OK]},
                                         x_message("not the response"), x_done()]})
        brief = self.brief("decide", "codex")
        self.assertEqual(self.start(brief).returncode, 0)
        code, found = self.finished(brief)
        self.assertEqual((code, found[0]["state"]), (0, "succeeded"), found)
        with open(self.paths("decide")["output"]) as handle:
            self.assertEqual(handle.read(), DECISION_OK)

    def test_codex_without_o_file_uses_the_last_message(self):
        self.scenario({"*": x_start() + [x_message(REVIEW_OK), x_done()]})
        brief = self.brief("review", "codex")
        self.run_fg(brief)
        self.assertEqual(self.status(brief)[1][0]["state"], "succeeded")

    def test_codex_work_run(self):
        self.scenario({"*": S.codex_success()})
        brief = self.brief("work", "codex")
        done = self.run_fg(brief)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("started: %s\nrun: %s\nstate: succeeded\n"
                                               % (brief, brief)), done.stdout)
        with open(os.path.join(self.paths()["cli"], "response.md")) as handle:
            self.assertEqual(handle.read(), "done")

    def test_halt_output_is_a_succeeded_run(self):
        self.scenario({"*": S.claude_success(WORK_HALT)})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"]), (0, "succeeded"))
        self.assertEqual(found[0]["message"], "status: halt (needs-human)")

    def test_permission_denial_alone_is_not_a_failure(self):
        denial = [{"tool_name": "Bash", "tool_input": {"command": "touch x"}}]
        self.scenario({"*": [c_init(), c_tool("Bash", command="touch /x"),
                             {"emit": {"type": "user", "message": {"content": [
                                 {"type": "tool_result", "is_error": True,
                                  "content": "Operation not permitted"}]}}},
                             c_result(REVIEW_OK, permission_denials=denial)]})
        brief = self.brief("review", "claude")
        self.run_fg(brief)
        self.assertEqual(self.status(brief)[1][0]["state"], "succeeded")


class Failures(S.LifecycleCase):
    def outcome(self, steps, kind="work", provider="claude"):
        self.scenario({"*": steps})
        brief = self.brief(kind, provider)
        done = self.run_fg(brief)
        code, found, _ = self.status(brief)
        self.assertEqual(code, 1, found)
        self.assertEqual(done.returncode, 1)
        return found[0]

    def incomplete(self, kind="work"):
        directory = os.path.dirname(self.paths(kind)["output"])
        name = os.path.basename(self.paths(kind)["output"])[:-3]
        return [n for n in os.listdir(directory) if n.startswith(name + ".incomplete-")]

    def test_exit_0_with_no_output(self):
        found = self.outcome([c_init(), c_result("done")])
        self.assertEqual((found["state"], found["category"]), ("failed", "invalid-output"))
        self.assertIn("wrote no output file", found["message"])

    def test_no_final_result_event(self):
        found = self.outcome([c_init(), {"write": ["{output}", WORK_OK]}, c_text("bye")])
        self.assertEqual((found["state"], found["category"]), ("failed", "crash"))
        self.assertIn("did not end in the CLI's success result", found["message"])
        self.assertFalse(os.path.exists(self.paths()["output"]))
        renamed = self.incomplete()
        self.assertEqual(len(renamed), 1)
        self.assertRegex(renamed[0], r"^work\.incomplete-\d{8}-\d{6}\.md$")
        self.assertIn(renamed[0], found["message"])

    def test_codex_captured_run_without_any_response(self):
        found = self.outcome(x_start() + [x_done()], kind="review", provider="codex")
        self.assertEqual(found["category"], "invalid-output")
        self.assertIn("no final response", found["message"])

    def test_codex_no_final_result_event(self):
        found = self.outcome(x_start() + [{"write": ["{output}", WORK_OK]}], provider="codex")
        self.assertEqual(found["category"], "crash")

    def test_events_after_the_result(self):
        found = self.outcome(S.claude_success() + [c_text("more")])
        self.assertEqual(found["category"], "crash")

    def test_invalid_frontmatter(self):
        found = self.outcome(S.claude_success("---\nstatus: done\n---\n"))
        self.assertEqual(found["category"], "invalid-output")
        self.assertIn('status: "done" is not complete or halt', found["message"])
        self.assertEqual(len(self.incomplete()), 1)

    def test_halt_without_reason_and_unclosed_frontmatter(self):
        for output, needle in (("---\nstatus: halt\n---\n", "halt_reason"),
                               ("---\nstatus: complete\n", "not closed")):
            with self.subTest(output=output):
                for name in os.listdir(self.round_dir()):
                    if name.startswith("work.") and name != "work.brief.md":
                        path = os.path.join(self.round_dir(), name)
                        if os.path.isdir(path):
                            import shutil
                            shutil.rmtree(path)
                        else:
                            os.unlink(path)
                found = self.outcome(S.claude_success(output))
                self.assertEqual(found["category"], "invalid-output")
                self.assertIn(needle, found["message"])

    def test_review_without_verdict(self):
        bad = REVIEW_OK.replace("verdict: approve", "verdict: lgtm")
        found = self.outcome(S.claude_success(bad, write=False), kind="review")
        self.assertEqual(found["category"], "invalid-output")
        self.assertFalse(os.path.exists(self.paths("review")["output"]))

    def test_preamble_before_frontmatter(self):
        found = self.outcome(S.claude_success(REVIEW_OK, write=False,
                                              result="Here is my review:\n\n" + REVIEW_OK),
                             kind="review")
        self.assertEqual(found["category"], "invalid-output")
        self.assertIn("not a valid output", found["message"])
        self.assertFalse(os.path.exists(self.paths("review")["output"]))

    def test_two_fences_are_not_stripped(self):
        twice = "```\n```\n" + REVIEW_OK + "```\n```\n"
        found = self.outcome(S.claude_success(REVIEW_OK, write=False, result=twice),
                             kind="review")
        self.assertEqual(found["category"], "invalid-output")

    def test_not_logged_in(self):
        claude = self.outcome([c_init(), c_error("authentication_failed", "Not logged in"),
                               c_result("Not logged in · Please run /login", True),
                               {"exit": 1}])
        self.assertEqual(claude["category"], "not-logged-in")
        self.assertIn("Not logged in", claude["message"])

    def test_codex_not_logged_in(self):
        steps = x_start() + [x_error("Reconnecting... %d/5 (unexpected status 401 "
                                     "Unauthorized)" % n) for n in range(1, 4)] + [{"exit": 1}]
        self.assertEqual(self.outcome(steps, provider="codex")["category"], "not-logged-in")

    def test_usage_limit(self):
        text = "You've hit your 5-hour limit · resets 9:40pm"
        claude = self.outcome([c_init(), c_error("rate_limit", text),
                               c_result(text, True, api_error_status=429), {"exit": 1}])
        self.assertEqual(claude["category"], "usage-limit")
        self.assertIn("5-hour limit", claude["message"])

    def test_codex_usage_limit(self):
        steps = x_start() + [x_failed("You've hit your usage limit. Try again later."),
                             {"exit": 1}]
        self.assertEqual(self.outcome(steps, provider="codex")["category"], "usage-limit")

    def test_codex_usage_limit_on_stderr(self):
        steps = x_start() + [{"stderr": "ERROR: usageLimitExceeded\n"}, x_failed("stream error"),
                             {"exit": 1}]
        self.assertEqual(self.outcome(steps, provider="codex")["category"], "usage-limit")

    def test_bad_request(self):
        claude = self.outcome([c_init(), c_error("model_not_found", "issue with the model"),
                               c_result("issue with the model", True, api_error_status=404),
                               {"exit": 1}])
        self.assertEqual(claude["category"], "bad-request")

    def test_codex_bad_request(self):
        steps = x_start() + [x_failed('{"type":"error","error":{"type":"invalid_request_error",'
                                      '"message":"Invalid value: \'bogus\'"},"status":400}'),
                             {"exit": 1}]
        self.assertEqual(self.outcome(steps, provider="codex")["category"], "bad-request")
        steps = x_start() + [x_failed("The 'x' model is not supported when using Codex with a "
                                      "ChatGPT account."), {"exit": 1}]
        self.assertEqual(self.outcome_again(steps)["category"], "bad-request")

    def outcome_again(self, steps):
        import shutil
        shutil.rmtree(self.paths()["cli"])
        return self.outcome(steps, provider="codex")

    def test_unknown_error_is_crash(self):
        found = self.outcome([c_init(), c_error("overloaded", "Overloaded"),
                              c_result("Overloaded", True), {"exit": 1}])
        self.assertEqual(found["category"], "crash")
        self.assertIn("the CLI exited 1", found["message"])

    def test_nonzero_exit_with_a_success_result(self):
        found = self.outcome(S.claude_success() + [{"exit": 3}])
        self.assertEqual(found["category"], "crash")
        self.assertEqual(len(self.incomplete()), 1)

    def test_killed_cli(self):
        found = self.outcome([c_init(), {"write": ["{output}", WORK_OK]},
                              {"kill_self": "SIGKILL"}])
        self.assertEqual(found["category"], "crash")
        self.assertIn("killed by signal 9", found["message"])
        self.assertEqual(len(self.incomplete()), 1)

    def test_stderr_tail_is_the_message(self):
        found = self.outcome([{"stderr": "first\nfatal: something broke\n"}, {"exit": 2}])
        self.assertEqual(found["category"], "crash")
        self.assertIn("fatal: something broke", found["message"])

    def test_output_symlink_written_by_the_run(self):
        target = self.write(os.path.join(self.base, "elsewhere.md"), WORK_OK)
        before = S.snapshot(target)
        found = self.outcome([c_init(), {"symlink": [target, "{output}"]}, c_result("ok")])
        self.assertEqual(found["category"], "invalid-output")
        self.assertIn("symlink", found["message"])
        self.assertEqual(S.snapshot(target), before)
        renamed = self.incomplete()
        self.assertTrue(os.path.islink(os.path.join(self.round_dir(), renamed[0])))

    def test_output_directory(self):
        found = self.outcome([c_init(), {"mkdir": "{output}"}, c_result("ok")])
        self.assertEqual(found["category"], "invalid-output")
        self.assertIn("not a regular file", found["message"])
        self.assertTrue(os.path.isdir(os.path.join(self.round_dir(), self.incomplete()[0])))


class Refusals(S.LifecycleCase):
    def test_refused_brief_is_recorded(self):
        brief = self.brief("work", "claude", launch="native")
        done = self.start(brief)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stdout.startswith("refused: %s: " % brief), done.stdout)
        self.assertIn("only launch: cli briefs are started", done.stdout)
        cli = self.paths()["cli"]
        self.assertEqual(os.listdir(cli), ["status.json"])
        code, found, _ = self.status(brief)
        self.assertEqual(code, 1)
        self.assertEqual((found[0]["state"], found[0]["category"], found[0]["log"]),
                         ("failed", "refused", "null"))
        self.assertEqual(found[0]["provider"], "claude")
        self.assertIn("only launch: cli", found[0]["message"])

    def test_missing_binary(self):
        os.unlink(self.clis["codex"])
        brief = self.brief("review", "codex")
        done = self.start(brief)
        self.assertEqual(done.returncode, 1)
        code, found, _ = self.status(brief)
        self.assertEqual((found[0]["state"], found[0]["category"]), ("failed", "missing-binary"))

    def test_launch_error(self):
        with open(self.clis["claude"], "wb") as handle:
            handle.write(b"\x00\x01\x02 not a program\n")
        brief = self.brief("work", "claude")
        done = self.start(brief)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertTrue(done.stdout.startswith("failed: %s: launch-error: " % brief), done.stdout)
        code, found, _ = self.status(brief)
        self.assertEqual((found[0]["state"], found[0]["category"]), ("failed", "launch-error"))

    def test_one_refusal_does_not_hide_the_others(self):
        self.scenario({"*": S.claude_success(REVIEW_OK, write=False)})
        good = self.brief("review", "claude", reviewer="review")
        bad = self.brief("review", "claude", reviewer="security", model="gpt-6")
        outside = os.path.join(self.base, "work.brief.md")
        done = self.start(bad, good, outside, good)
        self.assertEqual(done.returncode, 1)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 4, done.stdout)
        self.assertTrue(lines[0].startswith("refused: %s: " % bad))
        self.assertEqual(lines[1], "started: %s" % good)
        self.assertTrue(lines[2].startswith("refused: %s: " % outside))
        self.assertIn("not recorded", lines[2])
        self.assertTrue(lines[3].startswith("exists: %s: " % good))
        self.assertFalse(os.path.exists(os.path.join(self.base, "work.cli")))
        code, found = self.finished(good, bad)
        self.assertEqual([f["state"] for f in found], ["succeeded", "failed"])
        self.assertEqual(code, 1)

    def test_missing_brief_is_not_recorded(self):
        brief = self.paths("decide")["brief"]
        done = self.start(brief)
        self.assertEqual(done.returncode, 1)
        self.assertIn("not recorded", done.stdout)
        self.assertFalse(os.path.lexists(self.paths("decide")["cli"]))

    def test_usage_errors_exit_3(self):
        brief = self.brief("work", "claude")
        for args in (["start", brief], ["start", "--data-root", self.root, "relative"],
                     ["run", "--data-root", self.root, brief, brief],
                     ["start", "--data-root", self.root, "--data-root", self.root, brief],
                     ["wait", "relative.brief.md"], ["wait", brief, "--timeout", "-1"],
                     ["wait", brief, "--timeout", "x"], ["status"],
                     ["status", "/abs/not-a-brief.md"], ["status", "/abs/other.brief.md"]):
            with self.subTest(args=args):
                done = self.launcher(*args)
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertEqual(done.stdout, "")
                self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertFalse(os.path.lexists(self.paths()["cli"]))

    def test_untrusted_data_root(self):
        brief = self.brief("work", "claude")
        os.unlink(os.path.join(self.root, "config.md"))
        done = self.start(brief)
        self.assertEqual(done.returncode, 1)
        self.assertIn("not recorded: the data root is not trusted", done.stdout)
        self.assertFalse(os.path.lexists(self.paths()["cli"]))


class Exists(S.LifecycleCase):
    def test_stale_output_or_cli_directory(self):
        brief = self.brief("work", "claude")
        output = self.write(self.paths()["output"], WORK_OK)
        done = self.start(brief)
        self.assertEqual(done.returncode, 0)
        self.assertTrue(done.stdout.startswith("exists: %s: " % brief))
        self.assertFalse(os.path.lexists(self.paths()["cli"]))
        self.assertEqual(self.status(brief)[1][0]["state"], "anomaly")
        os.unlink(output)
        os.mkdir(self.paths()["cli"])
        done = self.start(brief)
        self.assertTrue(done.stdout.startswith("exists: %s: " % brief))
        self.assertEqual(os.listdir(self.paths()["cli"]), [])

    def test_run_reports_an_existing_run(self):
        self.scenario({"*": S.claude_success()})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        done = self.run_fg(brief)
        self.assertTrue(done.stdout.startswith("exists: "), done.stdout)
        self.assertIn("state: succeeded", done.stdout)
        self.assertEqual(done.returncode, 0)

    def test_output_changed_after_success(self):
        self.scenario({"*": S.claude_success()})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        self.assertEqual(self.status(brief)[0], 0)
        with open(self.paths()["output"], "w") as handle:
            handle.write("---\nstatus: maybe\n---\n")
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"], found[0]["category"]),
                         (1, "failed", "invalid-output"))
        self.assertIn("no longer valid", found[0]["message"])
        os.unlink(self.paths()["output"])
        os.symlink(os.path.join(self.base, "x.md"), self.paths()["output"])
        found = self.status(brief)[1][0]
        self.assertEqual(found["category"], "invalid-output")
        self.assertIn("symlink", found["message"])


class States(S.LifecycleCase):
    def test_not_started_and_anomaly(self):
        brief = self.brief("work", "claude")
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"]), (1, "not-started"))
        code, found, _ = self.wait(brief, timeout=5)
        self.assertEqual((code, found[0]["state"]), (1, "not-started"))
        os.mkdir(self.paths()["output"])
        self.assertEqual(self.status(brief)[1][0]["state"], "anomaly")
        os.rmdir(self.paths()["output"])
        self.write(self.paths()["cli"], "a file")
        self.assertEqual(self.status(brief)[1][0]["state"], "anomaly")

    def test_interrupted_without_status_or_lock(self):
        brief = self.brief("work", "claude")
        os.mkdir(self.paths()["cli"])
        found = self.status(brief)[1][0]
        self.assertEqual(found["state"], "interrupted")
        self.write(os.path.join(self.paths()["cli"], "status.json"), "{not json")
        self.assertEqual(self.status(brief)[1][0]["state"], "interrupted")

    def test_running_status_with_free_lock_is_interrupted(self):
        brief = self.brief("work", "claude")
        os.mkdir(self.paths()["cli"])
        self.write(os.path.join(self.paths()["cli"], "status.json"),
                   json.dumps({"state": "running", "provider": "claude"}))
        self.write(os.path.join(self.paths()["cli"], "lock"), "")
        self.write(self.paths()["output"], WORK_OK)  # valid, but never recorded
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"]), (1, "interrupted"))

    def test_unknown_category_reads_as_crash(self):
        brief = self.brief("work", "claude")
        os.mkdir(self.paths()["cli"])
        self.write(os.path.join(self.paths()["cli"], "status.json"),
                   json.dumps({"state": "failed", "category": "weird\x1b[31m",
                               "message": "line one\nline two\x07"}))
        found = self.status(brief)[1][0]
        self.assertEqual(found["category"], "crash")
        self.assertEqual(found["message"], "line one line two")

    def test_status_and_wait_change_nothing(self):
        self.scenario({"*": S.claude_success()})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        cli = self.paths()["cli"]

        def listing():
            return sorted((n, os.lstat(os.path.join(cli, n)).st_mtime_ns,
                           os.lstat(os.path.join(cli, n)).st_size) for n in os.listdir(cli)) + \
                sorted(os.listdir(self.round_dir()))
        before = listing()
        self.status(brief)
        self.wait(brief, timeout=1)
        self.assertEqual(listing(), before)

    def test_exit_codes(self):
        self.scenario({"review": S.claude_success(REVIEW_OK, write=False),
                       "security": [c_init(), c_result("no", True), {"exit": 1}],
                       "slow": [c_init(), {"wait_for": self.sig("go")},
                                c_result(REVIEW_OK)]})
        a = self.brief("review", "claude", reviewer="review")
        b = self.brief("review", "claude", reviewer="security")
        c = self.brief("review", "claude", reviewer="slow")
        self.run_fg(a)
        self.run_fg(b)
        self.assertEqual(self.status(a)[0], 0)
        self.assertEqual(self.status(a, b)[0], 1)
        self.assertEqual(self.start(c).returncode, 0)
        self.assertEqual(self.status(a, b, c)[0], 2)
        self.assertEqual(self.status(a, c)[0], 2)
        self.go("go")
        code, found = self.finished(a, c)
        self.assertEqual(code, 0)
        self.assertEqual(self.status(a, b, c)[0], 1)


class Progress(S.LifecycleCase):
    def test_activity_updates_during_a_run(self):
        self.scenario({"*": [
            c_init(), c_tool("Bash", command="git log", description="Step one\x1b[31m\nred"),
            {"wait_for": self.sig("one")},
            {"sleep": 0.6},  # the supervisor writes activity at most twice a second
            c_tool("Read", file_path="/a/b.txt"),
            {"wait_for": self.sig("two")},
            {"sleep": 0.6},
            x_or_text("x" * 500),
            {"wait_for": self.sig("three")},
        ] + S.claude_success()[2:]})
        brief = self.brief("work", "claude")
        self.assertEqual(self.start(brief).returncode, 0)

        def activity():
            code, found, _ = self.status(brief)
            return found[0]["activity"] if found[0]["state"] == "running" else None
        first = self.until(lambda: (activity() or "").endswith("Bash: Step one [31m red") and
                           activity(), message="first activity")
        self.assertRegex(first, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d Bash: Step one \[31m red$")
        self.go("one")
        self.until(lambda: (activity() or "").endswith("Read: /a/b.txt"), message="second")
        code, found, done = self.wait(brief, timeout=0)
        self.assertEqual(code, 2)
        self.assertTrue(found[0]["activity"].endswith("Read: /a/b.txt"))
        self.go("two")
        long_line = self.until(lambda: (activity() or "").find("says: xxx") >= 0 and activity(),
                               message="third")
        self.assertTrue(long_line.endswith("..."))
        self.assertLess(len(long_line), 260)
        self.go("three")
        code, found = self.finished(brief)
        self.assertEqual(code, 0)

    def test_malformed_unknown_and_large_events_are_ignored(self):
        self.scenario({"*": [
            {"raw": "not json\n"}, {"raw": "[1, 2]\n"}, {"raw": '{"no_type": 1}\n'},
            {"raw": "\xff\xfe garbage\n"}, {"emit": {"type": "unheard.of", "x": [1]}},
            {"emit": {"type": "assistant", "message": "a string, not a map"}},
            {"emit": {"type": "assistant", "message": {"content": [{"type": "tool_use",
                                                                    "name": ["x"]}]}}},
            {"big_line": 9 * 1024 * 1024},
            c_init(),
        ] + S.claude_success()[1:]})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"]), (0, "succeeded"), found)
        status = self.status_json()
        self.assertGreaterEqual(status["ignored_lines"], 5)
        size = os.path.getsize(os.path.join(self.paths()["cli"], "events.jsonl"))
        self.assertGreater(size, 9 * 1024 * 1024)

    def test_deeply_nested_events_are_ignored(self):
        # Past every supported interpreter's JSON nesting limit (which differs by version).
        depth = 100000
        deep = "[" * depth + "]" * depth
        self.scenario({"*": [c_init(), {"raw": deep + "\n"},
                             {"raw": '{"type":"assistant","message":{"content":[{"type":'
                                     '"tool_use","name":"Bash","input":' + "{\"a\":" * depth +
                                     "1" + "}" * depth + "}]}}\n"},
                             c_tool("Bash", command="after")] + S.claude_success()[2:]})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"]), (0, "succeeded"), found)
        self.assertGreaterEqual(self.status_json()["ignored_lines"], 2)

    def test_an_oversized_result_fails(self):
        huge = "---\nstatus: complete\nverdict: approve\n---\n" + "y" * (9 * 1024 * 1024)
        self.scenario({"*": [c_init(), c_result(huge)]})
        brief = self.brief("review", "claude")
        self.run_fg(brief)
        found = self.status(brief)[1][0]
        self.assertEqual((found["state"], found["category"]), ("failed", "crash"))
        self.assertIn("too large", found["message"])

    def test_final_line_without_newline(self):
        self.scenario({"*": [c_init(), {"write": ["{output}", WORK_OK]},
                             {"raw": json.dumps(c_result("ok")["emit"])}]})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        self.assertEqual(self.status(brief)[1][0]["state"], "succeeded")


def x_or_text(text):
    return c_text(text)


class Lifetimes(S.LifecycleCase):
    def test_start_returns_while_the_run_goes_on(self):
        self.scenario({"*": [c_init(), {"touch": self.sig("running")},
                             {"wait_for": self.sig("go")}] + S.claude_success()[1:]})
        brief = self.brief("work", "claude")
        begun = time.time()
        done = self.start(brief)
        self.assertLess(time.time() - begun, 10)
        self.assertEqual(done.returncode, 0)
        self.until(lambda: os.path.exists(self.sig("running")), message="the CLI")
        status = self.status_json()
        supervisor = status["supervisor_pid"]
        self.assertTrue(S.alive(supervisor))
        self.assertNotEqual(os.getsid(supervisor), os.getsid(0))
        self.assertEqual(self.status(brief)[1][0]["state"], "running")
        self.go("go")
        code, found = self.finished(brief)
        self.assertEqual(code, 0)

    def test_killed_supervisor(self):
        self.scenario({"*": [c_init(), {"touch": self.sig("running")},
                             {"wait_for": self.sig("go")}] + S.claude_success()[1:]})
        brief = self.brief("work", "claude")
        self.start(brief)
        self.until(lambda: os.path.exists(self.sig("running")), message="the CLI")
        status = self.status_json()
        os.kill(status["supervisor_pid"], signal.SIGKILL)
        self.until(lambda: not S.alive(status["supervisor_pid"]), message="supervisor gone")
        # The CLI still holds the lock: never interrupted while it runs.
        self.assertTrue(S.alive(status["cli_pid"]))
        self.assertEqual(self.status(brief)[1][0]["state"], "running")
        self.go("go")
        self.until(lambda: not S.alive(status["cli_pid"]), message="the CLI exits")
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"]), (1, "interrupted"))

    def test_cli_outlives_its_supervisor(self):
        self.scenario({"*": [{"ignore": ["SIGPIPE", "SIGTERM", "SIGHUP"]},
                             {"touch": self.sig("running")}, {"wait_for": self.sig("go")},
                             {"write": ["{output}", WORK_OK]}, {"exit": 0}]})
        brief = self.brief("work", "claude")
        self.start(brief)
        self.until(lambda: os.path.exists(self.sig("running")), message="the CLI")
        status = self.status_json()
        os.kill(status["supervisor_pid"], signal.SIGKILL)
        time.sleep(0.3)
        code, found, _ = self.wait(brief, timeout=1)
        self.assertEqual((code, found[0]["state"]), (2, "running"))
        self.go("go")
        self.until(lambda: not S.alive(status["cli_pid"]), message="the CLI exits")
        # Its valid output was never recorded by a supervisor: interrupted, not succeeded.
        self.assertEqual(self.status(brief)[1][0]["state"], "interrupted")

    def test_process_group_is_stopped_when_the_cli_exits(self):
        self.scenario({"*": [{"child": [60, self.sig("child.pid")]},
                             {"wait_for": self.sig("child.pid")}] + S.claude_success()})
        brief = self.brief("work", "claude")
        begun = time.time()
        self.run_fg(brief)
        self.assertLess(time.time() - begun, 20)
        with open(self.sig("child.pid")) as handle:
            child = int(handle.read())
        self.until(lambda: not S.alive(child), timeout=5, message="the child is stopped")
        self.assertEqual(self.status(brief)[1][0]["state"], "succeeded")

    def test_a_final_state_wins_over_a_lock_held_by_a_leftover(self):
        # A process that left the CLI's process group keeps its hold on the lock; the
        # recorded final state still decides.
        self.scenario({"*": [{"daemon": [30, self.sig("daemon.pid")]},
                             {"wait_for": self.sig("daemon.pid")}] + S.claude_success()})
        brief = self.brief("work", "claude")
        self.run_fg(brief)
        with open(self.sig("daemon.pid")) as handle:
            daemon = int(handle.read())
        self.assertTrue(S.alive(daemon))
        code, found, _ = self.status(brief)
        self.assertEqual((code, found[0]["state"]), (0, "succeeded"))
        os.kill(daemon, signal.SIGKILL)

    def test_parallel_runs(self):
        steps = [c_init(), {"touch": self.sig("{name}.running")},
                 {"wait_for": self.sig("go")}] + S.claude_success(REVIEW_OK, write=False)[1:]
        self.scenario({"*": steps})
        briefs = [self.brief("review", "claude", reviewer=n) for n in ("one", "two", "three")]
        done = self.start(*briefs)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(done.stdout.count("started: "), 3)
        for name in ("one", "two", "three"):
            self.until(lambda: os.path.exists(self.sig(name + ".running")), message=name)
        code, found, _ = self.status(*briefs)
        self.assertEqual((code, [f["state"] for f in found]), (2, ["running"] * 3))
        self.go("go")
        code, found = self.finished(*briefs)
        self.assertEqual((code, [f["state"] for f in found]), (0, ["succeeded"] * 3))

    def test_wait_timeout(self):
        self.scenario({"*": [c_init(), {"wait_for": self.sig("go")}, {"exit": 1}]})
        brief = self.brief("work", "claude")
        self.start(brief)
        begun = time.time()
        code, found, _ = self.wait(brief, timeout=1)
        self.assertLess(time.time() - begun, 8)
        self.assertEqual((code, found[0]["state"]), (2, "running"))
        self.go("go")
        self.assertEqual(self.finished(brief)[0], 1)

    def test_sigterm_to_the_supervisor_stops_the_cli(self):
        self.scenario({"*": [c_init(), {"touch": self.sig("running")},
                             {"wait_for": self.sig("never")}]})
        brief = self.brief("work", "claude")
        self.start(brief)
        self.until(lambda: os.path.exists(self.sig("running")), message="the CLI")
        status = self.status_json()
        os.kill(status["supervisor_pid"], signal.SIGTERM)
        code, found = self.finished(brief)
        self.assertEqual((code, found[0]["category"]), (1, "crash"))
        self.assertIn("stopped by signal 15", found[0]["message"])
        self.assertFalse(S.alive(status["cli_pid"]))


class PlantedLinks(S.LifecycleCase):
    """Symlinks and hard links planted at every path the launcher writes, by an orchestrator
    (here the stand-in, which is not sandboxed) or by the run in work/: nothing outside the
    run's own files changes, and no link is written through."""

    def setUp(self):
        super().setUp()
        self.sentinel = self.write(os.path.join(self.base, "sentinel.md"), REVIEW_OK)
        self.outside = os.path.join(self.base, "outside")
        os.mkdir(self.outside)

    def tree(self):
        """Everything under the scratch base except the run's own files."""
        found = {}
        run_names = ("work.", "review.", "decision.")
        for directory, dirs, files in os.walk(self.base):
            if directory.startswith(os.path.join(self.root, "runtime")) or \
                    directory.startswith(self.signals):
                continue
            for name in files + [d for d in dirs if os.path.islink(os.path.join(directory, d))]:
                path = os.path.join(directory, name)
                in_round = directory in (self.round_dir(), os.path.join(self.round_dir(), "reviews"))
                if in_round and name.startswith(run_names) and not name.endswith(".brief.md"):
                    continue
                if ".cli" in path.split(os.sep)[-2]:
                    continue
                st = os.lstat(path)
                if os.path.islink(path):
                    content = os.readlink(path)
                else:
                    with open(path, "rb") as handle:
                        content = handle.read()
                found[path] = (content, st.st_ino, st.st_mtime_ns, st.st_mode)
        return found

    def test_orchestrator_plants_links_in_cli_and_at_the_output(self):
        cli = "{cli}"
        steps = [c_init(),
                 {"symlink": [self.sentinel, cli + "/status.json"]},
                 {"symlink": [self.sentinel, cli + "/response.md"]},
                 {"symlink": [self.sentinel, cli + "/events.jsonl"]},
                 {"symlink": [self.sentinel, cli + "/.output.md.tmp-000000000000"]},
                 {"hardlink": [self.sentinel, cli + "/stderr.log"]},
                 {"symlink": [self.sentinel, "{output}"]},
                 {"sleep": 0.7},
                 c_tool("Bash", command="activity after the swap"),
                 {"sleep": 0.7},
                 {"stderr": "stderr after the swap\n"}] + \
            S.claude_success(REVIEW_OK, write=False)[1:]
        self.scenario({"*": steps})
        brief = self.brief("review", "claude")
        before = self.tree()
        sentinel = S.snapshot(self.sentinel)
        self.run_fg(brief)
        self.assertEqual(S.snapshot(self.sentinel)[:3], sentinel[:3])  # nlink: the planted link
        after = self.tree()
        self.assertEqual(after.pop(self.sentinel)[:3], before.pop(self.sentinel)[:3])
        self.assertEqual(after, before)
        found = self.status(brief)[1][0]
        # The planted output link made the capture fail: never written through, renamed aside.
        self.assertEqual((found["state"], found["category"]), ("failed", "invalid-output"))
        self.assertIn("appeared at the output path", found["message"])
        cli = self.paths("review")["cli"]
        self.assertFalse(os.path.islink(os.path.join(cli, "status.json")))
        aside = [n for n in os.listdir(os.path.join(self.round_dir(), "reviews"))
                 if n.startswith("review.incomplete-")]
        self.assertTrue(os.path.islink(os.path.join(self.round_dir(), "reviews", aside[0])))

    def test_orchestrator_plants_a_hard_link_at_the_output(self):
        steps = [c_init(), {"hardlink": [self.sentinel, "{output}"]}] + \
            S.claude_success(DECISION_OK, write=False)[1:]
        self.scenario({"*": steps})
        brief = self.brief("decide", "claude")
        sentinel = S.snapshot(self.sentinel)
        self.run_fg(brief)
        found = self.status(brief)[1][0]
        self.assertEqual(found["category"], "invalid-output")
        snap = S.snapshot(self.sentinel)
        self.assertEqual(snap[:3], sentinel[:3])  # content, inode, mtime: never written

    def test_links_planted_in_work_change_nothing(self):
        names = ["status.json", "response.md", "events.jsonl", "output.md", "lock",
                 "prompt.md", "command.txt", "stderr.log", "work.md"]
        steps = [{"symlink": [self.sentinel, "{work}/" + n]} for n in names]
        steps += [{"hardlink": [self.sentinel, "{work}/hard.md"]},
                  {"symlink": ["{work}/../private", "{work}/private"]},
                  {"symlink": [self.outside, "{work}/outside"]}]
        self.scenario({"*": steps + S.codex_success()})
        brief = self.brief("work", "codex")
        before = self.tree()
        sentinel = S.snapshot(self.sentinel)
        self.run_fg(brief)
        self.assertEqual(self.status(brief)[1][0]["state"], "succeeded")
        self.assertEqual(S.snapshot(self.sentinel)[:3], sentinel[:3])
        after = self.tree()
        after.pop(self.sentinel)
        before.pop(self.sentinel)
        self.assertEqual(after, before)
        self.assertEqual(os.listdir(self.outside), [])

    def test_codex_o_file_link_is_not_followed(self):
        steps = x_start() + [{"symlink": [self.sentinel, "{o}"]}, x_message(DECISION_OK), x_done()]
        self.scenario({"*": steps})
        brief = self.brief("decide", "codex")
        self.run_fg(brief)
        self.assertEqual(self.status(brief)[1][0]["state"], "succeeded")
        with open(self.paths("decide")["output"]) as handle:
            self.assertEqual(handle.read(), DECISION_OK)  # the last message, not the link

    def test_planted_before_start(self):
        brief = self.brief("review", "claude")
        for target in (self.outside, self.sentinel):
            for planted in ("cli", "output"):
                with self.subTest(target=target, planted=planted):
                    path = self.paths("review")[planted]
                    os.symlink(target, path)
                    done = self.start(brief)
                    self.assertTrue(done.stdout.startswith("exists: "), done.stdout)
                    os.unlink(path)
        os.link(self.sentinel, self.paths("review")["output"])
        self.assertTrue(self.start(brief).stdout.startswith("exists: "))
        os.unlink(self.paths("review")["output"])
        self.assertEqual(os.listdir(self.outside), [])
        # A symlinked runtime/: refused before anything runs.
        os.symlink(self.outside, os.path.join(self.root, "runtime"))
        done = self.start(brief)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(os.listdir(self.outside), [])
        self.assertEqual(self.status(brief)[1][0]["state"], "failed")
        # A symlinked round directory: refused, not recorded.
        os.unlink(os.path.join(self.root, "runtime"))
        reviews = os.path.join(self.round_dir(), "reviews")
        os.rename(reviews, os.path.join(self.outside, "reviews"))
        os.symlink(os.path.join(self.outside, "reviews"), reviews)
        before = sorted(os.listdir(os.path.join(self.outside, "reviews")))
        done = self.start(os.path.join(reviews, "review.brief.md"))
        self.assertIn("not recorded", done.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(self.outside, "reviews"))), before)
