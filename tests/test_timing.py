import io
import json
from pathlib import Path
from unittest.mock import patch

import support
from harness_run import cli, timing

BASE = "tasks/004-x/attempts/01/rounds/01/"
BOOT = "a" * 36


class Timing(support.RootCase):
    def call(self, tick, command, boot=BOOT, fail=False):
        out, err = io.StringIO(), io.StringIO()
        argv = ["timing", "--job", self.job, "--data-root", self.root] + command.split()
        with patch.object(timing, "clock", return_value=(boot, tick, 900 - tick)):
            code = cli.main(argv, out, err)
        self.assertEqual(code, int(fail), err.getvalue())
        if not fail:
            return json.loads(out.getvalue())

    def launch(self, tick, name="work", source="cli"):
        return self.call(tick, "launch --source %s --brief %s%s.brief.md" %
                         (source, BASE, name))["seq"]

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
        self.call(15, "complete --run 3", "b" * 36)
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
        self.assertEqual(self.call(5, "show")["outstanding"], [1])
