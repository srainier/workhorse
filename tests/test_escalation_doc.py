"""The documented `start`/`run` invocations and escalation rule name the real interpreter,
never an `xcrun` shim (spec sections 8.1, 8.2, 9.7, 9.9; task 004 security C1)."""
import os
import re
import unittest

import support

SPEC = os.path.join(support.REPO, "docs", "spec.md")
RULES = os.path.join(support.REPO, "templates", "codex-harness.rules")

# `<harness...>/bin/harness-run start|run` as a command line, or as rule tokens.
COMMAND = re.compile(r"(\S+)\s+(\S+)\s+<harness[a-z_]*>/bin/harness-run\s+(start|run)\b")
TOKENS = re.compile(r'\[\s*"([^"]*)",\s*"([^"]*)",\s*"<harness[a-z_]*>/bin/harness-run",\s*'
                    r'"(start|run)"')
SHIMS = ("/usr/bin/", "env")


def _flat(path):
    with open(path) as handle:
        return re.sub(r"\s+", " ", handle.read().replace("`", " "))


class DocumentedInvocations(unittest.TestCase):
    def check(self, text, minimum):
        found = COMMAND.findall(text) + TOKENS.findall(text)
        self.assertGreaterEqual(len(found), minimum, found)
        for interpreter, flag, _ in found:
            with self.subTest(interpreter=interpreter):
                self.assertEqual((interpreter, flag), ("<python3>", "-I"))
        # No start/run invocation without an interpreter in front of it.
        for match in re.finditer(r"(\S+) <harness[a-z_]*>/bin/harness-run (start|run)\b", text):
            self.assertEqual(match.group(1), "-I", text[max(0, match.start() - 80):match.end()])
        for match in re.finditer(r"(\S*python3?\S*|env) -I <harness", text):
            self.assertFalse(match.group(1).startswith(SHIMS), match.group(0))

    def test_spec(self):
        # §8.2 step 3, and the rule in §9.7.
        self.check(_flat(SPEC), 2)

    def test_rules_template_if_present(self):
        if not os.path.exists(RULES):
            self.skipTest("templates/codex-harness.rules is written by task 007")
        self.check(_flat(RULES), 2)


if __name__ == "__main__":
    unittest.main()
