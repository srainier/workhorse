"""Every worked example of spec section 7.8, and the built-in types sweep."""
import support
from harness_run.settings import model_owner

# Section 7.8: config has {model: sonnet, effort: default}; built-in types say the same.


class ExamplesTest(support.RootCase):
    def test_1_existing_sonnet_type_on_codex(self):
        self.config({"model": "sonnet", "effort": "default", "provider": "codex"})
        self.task(workspaces=["api"])
        self.assertEqual(self.line("work"),
                         "codex / default / default / cli (provider-differs)")

    def test_2_claude_only_setup(self):
        self.task(model="opus")
        self.assertEqual(self.line("work"), "claude / opus / default / native (native)")
        self.assertEqual(self.line("review", worked="claude"),
                         "codex / default / default / cli (provider-differs)")
        self.config({"model": "sonnet", "effort": "default", "review_provider": "same"})
        self.assertEqual(self.line("review", worked="claude"),
                         "claude / sonnet / default / native (native)")

    def test_3_codex_orchestrator_resumes_a_claude_job(self):
        self.task_id = "002-x"
        self.task()
        brief = self.work_brief("claude", launch="native")
        self.assertEqual(self.line("review", "codex", work_brief=brief),
                         "codex / default / default / native (native)")
        self.assertEqual(self.line("work", "codex"),
                         "codex / default / default / native (native)")

    def test_4_review_after_the_work_run_was_switched(self):
        self.config({"model": "sonnet", "effort": "default", "provider": "codex"})
        self.project({"provider": "claude"})
        self.task(workspaces=[], reviewers=[
            {"name": "review", "type": "reviewer"},
            {"name": "security", "type": "reviewer", "provider": "same", "model": "opus"}])
        self.assertEqual(self.line("work"), "claude / sonnet / default / native (native)")
        brief = self.work_brief("claude", round_="02")
        self.assertEqual(self.line("review", work_brief=brief),
                         "codex / default / default / cli (provider-differs)")
        self.assertEqual(
            self.line("review", reviewer="security", work_brief=brief),
            "claude / opus / default / native (native)")

    def test_5_codex_work_with_a_workspace(self):
        self.task(workspaces=["api"])
        self.assertEqual(self.line("work", "codex"),
                         "codex / default / default / cli (codex-workspace)")
        self.assertEqual(self.line("review", "codex", worked="codex"),
                         "claude / sonnet / default / cli (provider-differs)")

    def test_6_the_same_with_native(self):
        self.task(workspaces=["api"])
        self.project({"launch": "native"})
        self.assertEqual(self.line("work", "codex"),
                         "codex / default / default / native (native)")
        self.type("project", "worker", model="sonnet", effort="default",
                  codex={"model": "gpt-6.1-sol"})
        self.assertEqual(self.line("work", "codex"),
                         "codex / gpt-6.1-sol / default / cli (native-model)")

    def test_7_blocks_and_levels(self):
        self.task(provider="codex", model="opus")
        self.type("project", "worker", codex={"model": "gpt-6.1-sol", "effort": "high"},
                  effort="low")
        self.assertEqual(self.line("work"),
                         "codex / gpt-6.1-sol / high / cli (provider-differs)")

    def test_8_effort_without_a_model(self):
        self.task(effort="ultra")
        self.assertEqual(self.resolve("work", "codex").effort, "ultra")
        self.assertEqual(self.resolve("work", "claude").effort, "default")

    def test_9_errors(self):
        self.type("project", "x", model="sonet", codex={"model": "gpt-1"})
        self.task(type="x", provider="codex")
        message = self.assertRefused()
        self.assertEqual(
            message, 'project:types/x.md: model: "sonet" is not a Claude or Codex model')
        self.task(provider="other")
        self.assertRefused("tasks/004-x/task.md: provider:", '"other"')
        self.task(codex={"model": "opus"})
        self.assertRefused("tasks/004-x/task.md: codex.model:", "Claude model")

    def test_10_without_native_effort(self):
        self.type("project", "worker", model="sonnet", effort="high")
        self.assertEqual(self.line("work", native_effort=False),
                         "claude / sonnet / high / cli (native-effort)")


class BuiltinTypesTest(support.RootCase):
    """Every built-in type resolves for both orchestrators; no Claude model reaches Codex."""

    RUNS = [("planner", "work"), ("worker", "work"), ("reviewer", "review"),
            ("plan-reviewer", "review"), ("decider", "decide")]

    def test_sweep(self):
        with open(support.os.path.join(support.REPO, "templates", "config.md")) as handle:
            self.write(support.os.path.join(self.root, "config.md"), handle.read())
        seen = set()
        for name, kind in self.RUNS:
            fields = {"type": name} if kind == "work" else {}
            reviewer = {"type": name} if kind == "review" else None
            for task_provider in (None, "claude", "codex"):
                extra = dict(fields)
                if task_provider:
                    extra.update(provider=task_provider, review_provider=task_provider,
                                 model="opus", effort="high")
                    if reviewer:
                        reviewer = {"type": name, "model": "opus", "effort": "max"}
                self.task(reviewer=reviewer, workspaces=["api"], **extra)
                # A task's provider does not reach decide runs; project defaults do.
                self.project({"provider": task_provider} if task_provider else {})
                for orchestrator in ("claude", "codex"):
                    for worked in ("claude", "codex"):
                        result = self.resolve(kind, orchestrator, worked=worked)
                        with self.subTest(name=name, orchestrator=orchestrator,
                                          task_provider=task_provider, worked=worked):
                            self.assertEqual(result.type_file, "harness:types/%s.md" % name)
                            if result.provider == "codex":
                                self.assertEqual(result.model, "default")
                                self.assertNotEqual(model_owner(result.model), "claude")
                            else:
                                self.assertNotEqual(model_owner(result.model), "codex")
                            if result.provider != orchestrator:
                                self.assertEqual(result.launch, "cli")
                            seen.add((name, orchestrator, result.provider))
        self.assertEqual(len(seen), len(self.RUNS) * 2 * 2)

    def test_the_list_is_complete(self):
        names = {f[:-3] for f in support.os.listdir(support.os.path.join(support.REPO, "types"))}
        self.assertEqual(names, {name for name, _ in self.RUNS})


if __name__ == "__main__":
    support.unittest.main()
