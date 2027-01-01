import io
import os
import subprocess
import json
from pathlib import Path
from unittest.mock import patch

import support
from harness_run import cli, timing

BASE = "tasks/004-x/attempts/01/rounds/01/"
BOOT = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


class Timing(support.RootCase):
    def call(self, tick, command, boot=BOOT, fail=False):
        if command == "show":
            command += " --detail"
        if "--run " in command:
            prefix, seq = command.split("--run ")
            command = prefix + "--run " + self.tokens[int(seq)]
        out, err = io.StringIO(), io.StringIO()
        argv = ["timing", "--job", self.job, "--data-root", self.root] + command.split()
        with patch.object(timing, "clock", return_value=(boot, tick, tick, 90000000 - tick)):
            code = cli.main(argv, out, err)
        self.assertEqual(code, int(fail), err.getvalue())
        if not fail:
            return json.loads(out.getvalue())

    def launch(self, tick, name="work", source="native"):
        event = self.call(tick, "launch --source %s --brief %s%s.brief.md" %
                         (source, BASE, name))
        self.tokens = getattr(self, "tokens", {})
        self.tokens[event["seq"]] = event["run"]
        return event["seq"]

    def test_sequential_wall_clock_rollback_and_gap(self):
        self.launch(1)
        self.call(5, "complete --run 1")
        self.call(8, "wait")
        self.call(10, "ready")
        self.call(10, "pause")
        self.call(30, "resume")
        self.launch(30, "reviews/api", "native")
        self.call(36, "complete --run 7")
        result = self.call(40, "show")
        self.assertEqual(result["totals_ms"], dict(active=10, waiting=2, paused=20, unknown=3))
        self.assertEqual(result["intervals"][1], [2, 3, "unknown", 3])
        self.assertEqual(sum(result["totals_ms"].values()), 35)

    def test_parallel(self):
        self.launch(0, "reviews/a")
        self.launch(2, "reviews/b", "native")
        self.call(5, "complete --run 1")
        self.call(9, "complete --run 2")
        report = self.call(10, "show")
        self.assertEqual(report["aggregate_ms"], 12)
        self.assertEqual(report["totals_ms"]["active"], 9)

    def test_supersession_duplicate_and_restart(self):
        self.launch(0)
        self.call(5, "interrupt --run 1")
        self.assertEqual(self.launch(6), 3)
        self.call(7, "complete --run 1", fail=True)
        event = self.call(9, "complete --run 3")
        self.assertEqual(self.call(12, "complete --run 3"), event)
        self.launch(14)
        self.call(20, "resume")
        self.call(21, "complete --run 5", fail=True)
        result = self.call(22, "show")
        self.assertEqual(len(result["events"]), 6)
        self.assertEqual(result["totals_ms"]["unknown"], 17)
        self.assertEqual(result["aggregate_ms"], 3)

    def test_clock_boundary(self):
        self.call(10, "pause")
        self.call(5, "resume")
        self.launch(6)
        self.call(15, "complete --run 3", BOOT.replace("a", "b"))
        self.call(20, "resume", None)
        result = self.call(21, "show")
        self.assertEqual(result["aggregate_ms"], 0)
        self.assertEqual([row[-1] for row in result["intervals"]], [None, 1, None, None])

    def test_legacy_links_partial_and_missing_sequence(self):
        path = Path(self.job, timing.FILE)
        self.assertEqual(self.call(1, "show")["events"], [])
        self.assertFalse(path.exists())
        path.symlink_to(Path(self.tmp, "outside"))
        self.call(1, "pause", fail=True)
        self.assertTrue(path.is_symlink())
        path.unlink()
        event = self.call(2, "pause")
        for raw in ("[", "{}", json.dumps([event, event])):
            path.write_text(raw)
            self.call(3, "resume", fail=True)
            self.assertEqual(path.read_text(), raw)

    def test_failed_replace_preserves_history(self):
        self.launch(1)
        with patch.object(timing.os, "rename", side_effect=OSError(5, "input/output error")):
            self.call(4, "complete --run 1", fail=True)
        self.assertEqual(self.call(5, "show")["outstanding"], [self.tokens[1]])

    def test_supervisor_bounds_exclude_poll_latency(self):
        self.launch(1, source="cli")
        path = Path(self.job, BASE, "work.cli/status.json")
        self.write(path, json.dumps(dict(state="succeeded", runner_spawn=[5, 5],
                                         runner_exit=[12, 12])))
        self.call(200, "complete --run 1")
        result = self.call(210, "show")
        self.assertEqual(result["aggregate_ms"], 7)
        self.assertEqual(result["dispatch_ms"], 199)
        self.assertEqual(result["totals_ms"]["unknown"], 192)

    def test_late_observation_sleep_and_abandoned_launch(self):
        self.launch(0)
        self.call(36000000, "complete --run 1")
        self.launch(36000001)
        self.call(36001000, "complete --run 3")
        events = self.call(36002000, "show")["events"]
        events[-1]["awake"] -= 500
        report = timing.replay(events, events[0]["job"])
        self.assertEqual(report["totals_ms"]["unknown"], 36001000)
        self.assertEqual(report["aggregate_ms"], 0)

    def test_clock_break_invalidates_entire_span(self):
        self.launch(0)
        self.launch(10, "reviews/another")
        self.call(20, "interrupt --run 2", None)
        self.call(30, "complete --run 1")
        result = self.call(40, "show")
        self.assertEqual(result["unmeasured"], 2)
        self.assertEqual(result["totals_ms"]["unknown"], 10)
        for mode, end in (("pause", "resume"), ("wait", "ready")):
            self.call(40, mode)
            self.call(41, end, None)
        self.assertGreaterEqual(self.call(42, "show")["unmeasured"], 4)

    def test_restore_does_not_reissue_tokens(self):
        self.call(1, "pause")
        path = Path(self.job, timing.FILE)
        before = path.read_bytes()
        self.call(2, "resume")
        self.launch(3)
        stale = self.tokens[3]
        path.write_bytes(before)
        self.call(4, "recover")
        self.launch(5)
        self.assertNotEqual(stale, self.tokens[3])
        self.tokens[99] = stale
        self.call(6, "complete --run 99", fail=True)
        self.assertEqual(self.call(7, "show")["totals_ms"]["unknown"], 4)
        self.call(8, "launch --source native --brief " + BASE + "work.brief.md", fail=True)

    def test_duplicate_keys_size_fsync_and_lock(self):
        path = Path(self.job, timing.FILE)
        event = self.call(1, "pause")
        path.write_text('[{"seq":1,' + json.dumps(event)[1:] + ']')
        self.call(2, "resume", fail=True)
        path.write_text(" " * timing.LIMIT + "[]")
        self.call(2, "resume", fail=True)
        path.unlink()
        with patch.object(os, "fsync", side_effect=OSError(5, "I/O")):
            self.call(1, "pause", fail=True)
        self.assertFalse(list(path.parent.glob(".timing.json.tmp-*")))
        with patch.object(timing.fcntl, "flock", side_effect=[BlockingIOError(), None]) as lock:
            self.call(1, "pause")
            self.assertEqual(lock.call_count, 2)

    def test_concurrent_launcher_processes(self):
        argv = [support.LAUNCHER, "timing", "--data-root", self.root, "--job", self.job]
        children = [subprocess.Popen(argv + ["launch", "--source", "native", "--brief",
                    BASE + "reviews/r%d.brief.md" % n], stdout=subprocess.PIPE)
                    for n in range(8)]
        tokens = [json.loads(p.communicate(timeout=15)[0])["run"] for p in children]
        summary = json.loads(subprocess.check_output(argv + ["show"]))
        self.assertCountEqual(summary["outstanding"], tokens)
        self.assertNotIn("events", summary)

    def test_platform_probe(self):
        from harness_run import runnerclock
        with patch.object(runnerclock.sys, "platform", "darwin"), \
                patch.object(subprocess, "check_output", return_value=BOOT.encode()) as sysctl:
            self.assertEqual(runnerclock.identity(), BOOT)
            self.assertEqual(sysctl.call_args.args[0][-1], "kern.bootsessionuuid")
            sysctl.return_value = b"unknown"
            self.assertIsNone(runnerclock.identity())
        with patch.object(runnerclock.time, "clock_gettime_ns", side_effect=[2000000, 1000000]):
            self.assertEqual(runnerclock.sample(), [2, 1])
