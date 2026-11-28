"""Each precedence level of provider, model, effort and launch (spec section 7)."""
import support


class Levels(support.RootCase):
    """Sets fields by level name and writes all files."""

    def setUp(self):
        super().setUp()
        # No level supplies anything unless a test says so.
        self.config({})

    def apply(self, kind, task=None, reviewer=None, type_=None, project=None, config=None,
              workspaces=()):
        self.task(reviewer=reviewer, workspaces=list(workspaces), **(task or {}))
        name = {"work": "worker", "review": "reviewer", "decide": "decider"}[kind]
        self.type("project", name, **(type_ or {}))
        self.project(project or {})
        self.config(config or {})


CHAINS = {
    "work": ("task", "type_", "project", "config"),
    "review": ("reviewer", "type_", "project", "config"),
    "decide": ("task", "type_", "project", "config"),
}


class ProviderTest(Levels):
    def walk(self, kind, steps, fallback, **resolve_options):
        """steps: [(level, field, value, expected)], highest first. All are set, then the
        highest is removed one at a time."""
        for start in range(len(steps) + 1):
            levels = {}
            for level, field, value, _ in steps[start:]:
                levels.setdefault(level, {})[field] = value
            self.apply(kind, **levels)
            expected = steps[start][3] if start < len(steps) else fallback
            with self.subTest(kind=kind, from_level=start):
                self.assertEqual(self.resolve(kind, **resolve_options).provider, expected)

    def test_work(self):
        steps = [("task", "provider", "codex", "codex"),
                 ("type_", "provider", "claude", "claude"),
                 ("project", "provider", "codex", "codex"),
                 ("config", "provider", "claude", "claude")]
        self.walk("work", steps, "codex", orchestrator="codex")
        self.walk("work", steps, "claude", orchestrator="claude")

    def test_orchestrator_value_at_each_level(self):
        for level in CHAINS["work"]:
            for orchestrator in ("claude", "codex"):
                lower = {"config": {"provider": "claude" if orchestrator == "codex" else "codex"}}
                lower.setdefault(level, {})["provider"] = "orchestrator"
                self.apply("work", **lower)
                self.assertEqual(
                    self.resolve("work", orchestrator).provider, orchestrator, level)

    def test_decide_skips_the_task(self):
        steps = [("type_", "provider", "codex", "codex"),
                 ("project", "provider", "claude", "claude"),
                 ("config", "provider", "codex", "codex")]
        self.walk("decide", steps, "claude")
        self.apply("decide", task={"provider": "codex"})
        self.assertEqual(self.resolve("decide").provider, "claude")
        self.apply("decide", task={"provider": "codex"}, config={"provider": "claude"})
        self.assertEqual(self.resolve("decide", "codex").provider, "claude")

    def test_review(self):
        steps = [("reviewer", "provider", "claude", "claude"),
                 ("task", "review_provider", "codex", "codex"),
                 ("type_", "provider", "claude", "claude"),
                 ("project", "review_provider", "codex", "codex"),
                 ("config", "review_provider", "claude", "claude")]
        for orchestrator in ("claude", "codex"):
            self.walk("review", steps, "codex", orchestrator=orchestrator, worked="claude")
            self.walk("review", steps, "claude", orchestrator=orchestrator, worked="codex")

    def test_work_and_default_provider_never_apply_to_reviews(self):
        self.apply("review", task={"provider": "claude"}, project={"provider": "claude"},
                   config={"provider": "claude"})
        self.assertEqual(self.resolve("review", worked="claude").provider, "codex")

    def test_review_provider_does_not_apply_to_work_or_decide(self):
        self.apply("work", task={"review_provider": "codex"},
                   project={"review_provider": "codex"}, config={"review_provider": "codex"})
        self.assertEqual(self.resolve("work").provider, "claude")
        self.assertEqual(self.resolve("decide").provider, "claude")

    def test_other_and_same_at_every_review_level(self):
        places = [("reviewer", "provider"), ("task", "review_provider"),
                  ("type_", "provider"), ("project", "review_provider"),
                  ("config", "review_provider")]
        for level, field in places:
            for worked, other in (("claude", "codex"), ("codex", "claude")):
                for value, expected in (("same", worked), ("other", other)):
                    self.apply("review", **{level: {field: value}})
                    for orchestrator in ("claude", "codex"):
                        with self.subTest(level=level, value=value, worked=worked):
                            result = self.resolve("review", orchestrator, worked=worked)
                            self.assertEqual(result.provider, expected)

    def test_orchestrator_as_reviewer_provider(self):
        self.apply("review", reviewer={"provider": "orchestrator"})
        self.assertEqual(self.resolve("review", "codex", worked="claude").provider, "codex")
        self.assertEqual(self.resolve("review", "claude", worked="claude").provider, "claude")

    def test_other_follows_the_given_rounds_work_brief(self):
        first = self.work_brief("claude", round_="01")
        second = self.work_brief("codex", round_="02")
        later = self.work_brief("claude", attempt="02", round_="01")
        for path, expected in ((first, "codex"), (second, "claude"), (later, "codex")):
            self.assertEqual(self.resolve("review", work_brief=path).provider, expected)

    def test_legacy_work_brief_means_claude(self):
        path = self.work_brief(provider=None)
        self.assertEqual(self.resolve("review", "codex", work_brief=path).provider, "codex")
        self.apply("review", reviewer={"provider": "same"})
        self.assertEqual(self.resolve("review", "codex", work_brief=path).provider, "claude")

    def test_work_brief_is_needed_only_for_other_and_same(self):
        self.assertRefused('"other" needs --work-brief', kind="review", work_brief=None)
        self.apply("review", config={"review_provider": "same"})
        self.assertRefused(
            "data:config.md: defaults.review_provider", "--work-brief",
            kind="review", work_brief=None)
        self.apply("review", reviewer={"provider": "codex"})
        self.assertEqual(self.resolve("review", work_brief=None).provider, "codex")

    def test_other_and_same_from_a_type_are_errors_only_when_selected(self):
        for value in ("other", "same"):
            for kind in ("work", "decide"):
                self.apply(kind, type_={"provider": value})
                self.assertRefused(
                    "project:types/", "provider", '"%s" is only for review' % value, kind=kind)
            self.apply("work", task={"provider": "codex"}, type_={"provider": value})
            self.assertEqual(self.resolve("work").provider, "codex")


class ModelTest(Levels):
    NAMES = {
        "claude": ["opus", "haiku", "fable", "claude-x-1"],
        "codex": ["gpt-1", "codex-2", "o3", "o4-mini"],
    }
    FALLBACK = {"claude": "sonnet", "codex": "default"}

    def walk(self, kind, provider, form):
        chain = CHAINS[kind]
        names = self.NAMES[provider]
        for start in range(len(chain) + 1):
            levels = {}
            for index in range(start, len(chain)):
                value = {"model": names[index]}
                levels[chain[index]] = value if form == "flat" else {provider: value}
            self.force_provider(kind, provider, levels)
            self.apply(kind, **levels)
            expected = names[start] if start < len(chain) else self.FALLBACK[provider]
            with self.subTest(kind=kind, provider=provider, form=form, from_level=start):
                result = self.resolve(kind)
                self.assertEqual((result.provider, result.model), (provider, expected))

    @staticmethod
    def force_provider(kind, provider, levels):
        field = "review_provider" if kind == "review" else "provider"
        levels.setdefault("config", {})[field] = provider

    def test_every_level_kind_provider_and_form(self):
        for kind in CHAINS:
            for provider in self.NAMES:
                for form in ("flat", "block"):
                    self.walk(kind, provider, form)

    def test_task_model_does_not_apply_to_reviews(self):
        self.apply("review", task={"model": "opus", "effort": "max", "codex": {"model": "gpt-1"}})
        self.assertEqual(self.line("review", worked="claude"),
                         "codex / default / default / cli (provider-differs)")
        self.assertEqual(self.line("review", worked="codex"),
                         "claude / sonnet / default / native (native)")

    def test_reviewer_entry_does_not_apply_to_work_or_decide(self):
        self.apply("work", reviewer={"model": "opus", "effort": "max"})
        for kind in ("work", "decide"):
            self.assertEqual(self.resolve(kind).model, "sonnet")
            self.assertEqual(self.resolve(kind).effort, "default")

    def test_block_beats_flat_at_the_same_level(self):
        self.apply("work", task={"model": "opus", "claude": {"model": "haiku"}})
        self.assertEqual(self.resolve().model, "haiku")

    def test_flat_beats_a_lower_block(self):
        self.apply("work", task={"model": "opus"}, type_={"claude": {"model": "haiku"}})
        self.assertEqual(self.resolve().model, "opus")

    def test_other_providers_values_are_skipped(self):
        self.apply("work", task={"provider": "codex", "model": "opus",
                                 "claude": {"model": "haiku"}},
                   type_={"model": "sonnet[1m]"}, project={"model": "claude-a"},
                   config={"model": "gpt-9"})
        self.assertEqual(self.resolve().model, "gpt-9")

    def test_explicit_default_stops_the_search(self):
        for form in ({"model": "default"}, {"claude": {"model": "default"}}):
            self.apply("work", task=form, type_={"model": "opus"})
            self.assertEqual(self.resolve().model, "default")
        self.apply("work", task={"provider": "codex", "codex": {"model": "default"}},
                   type_={"model": "gpt-1"})
        self.assertEqual(self.resolve().model, "default")

    def test_block_accepts_any_well_formed_name(self):
        for provider, name in (("claude", "my.org/model:v1[1m]"), ("codex", "x" * 100)):
            self.apply("work", task={"provider": provider, provider: {"model": name}})
            self.assertEqual(self.resolve().model, name)

    def test_flat_model_ownership(self):
        owned = {"claude": ["fable", "opus", "sonnet", "haiku", "opus[1m]", "claude-opus-5-5"],
                 "codex": ["gpt-6.1-sol", "codex-mini", "o1", "o4-mini"]}
        for provider, names in owned.items():
            for name in names:
                with self.subTest(name):
                    self.apply("work", task={"provider": provider, "model": name})
                    self.assertEqual(self.resolve().model, name)
                    other = "codex" if provider == "claude" else "claude"
                    self.apply("work", task={"provider": other, "model": name})
                    self.assertEqual(self.resolve().model, self.FALLBACK[other])


class EffortTest(Levels):
    VALUES = {"claude": ["low", "medium", "high", "xhigh"],
              "codex": ["none", "minimal", "ultra", "low"]}

    def walk(self, kind, provider, form):
        chain = CHAINS[kind]
        values = self.VALUES[provider]
        for start in range(len(chain) + 1):
            levels = {}
            for index in range(start, len(chain)):
                value = {"effort": values[index]}
                levels[chain[index]] = value if form == "flat" else {provider: value}
            ModelTest.force_provider(kind, provider, levels)
            self.apply(kind, **levels)
            expected = values[start] if start < len(chain) else "default"
            with self.subTest(kind=kind, provider=provider, form=form, from_level=start):
                result = self.resolve(kind)
                self.assertEqual((result.provider, result.effort), (provider, expected))

    def test_every_level_kind_provider_and_form(self):
        for kind in CHAINS:
            for provider in self.VALUES:
                for form in ("flat", "block"):
                    self.walk(kind, provider, form)

    def effort(self, provider, task, type_=None):
        self.apply("work", task=dict(task, provider=provider), type_=type_)
        return self.resolve().effort

    def test_flat_effort_follows_the_flat_model_of_its_level(self):
        lower = {"effort": "low"}
        self.assertEqual(
            self.effort("codex", {"model": "opus", "effort": "high"}, lower), "low")
        self.assertEqual(
            self.effort("claude", {"model": "gpt-1", "effort": "high"}, lower), "low")
        for model in ("default", "opus"):
            self.assertEqual(
                self.effort("claude", {"model": model, "effort": "high"}, lower), "high")
        self.assertEqual(self.effort("codex", {"effort": "high"}, lower), "high")

    def test_a_block_model_does_not_gate_the_flat_effort(self):
        task = {"model": "opus", "effort": "high", "codex": {"model": "gpt-1"}}
        self.assertEqual(self.effort("codex", task), "default")
        task = {"effort": "high", "codex": {"model": "gpt-1"}}
        self.assertEqual(self.effort("codex", task), "high")

    def test_block_effort_ignores_the_flat_model(self):
        task = {"model": "opus", "effort": "low", "codex": {"effort": "high"}}
        self.assertEqual(self.effort("codex", task), "high")

    def test_effort_of_the_other_provider_is_skipped(self):
        self.assertEqual(self.effort("claude", {"effort": "ultra"}, {"effort": "low"}), "low")
        self.assertEqual(self.effort("claude", {"effort": "minimal"}), "default")

    def test_explicit_default_stops_the_search(self):
        for form in ({"effort": "default"}, {"claude": {"effort": "default"}}):
            self.assertEqual(self.effort("claude", form, {"effort": "low"}), "default")

    def test_default_beside_the_other_model_is_skipped(self):
        task = {"model": "opus", "effort": "default"}
        self.assertEqual(self.effort("codex", task, {"effort": "low"}), "low")

    def test_model_and_effort_are_searched_independently(self):
        self.apply("work", task={"effort": "high"}, type_={"model": "opus", "effort": "low"})
        self.assertEqual(self.line(), "claude / opus / high / native (native)")
        self.apply("work", task={"model": "opus"}, config={"effort": "max"})
        self.assertEqual(self.line(), "claude / opus / max / native (native)")


class LaunchTest(Levels):
    def walk(self, kind, chain, **options):
        values = ["cli", "native", "cli", "native"][: len(chain)]
        for start in range(len(chain) + 1):
            levels = {chain[i]: {"launch": values[i]} for i in range(start, len(chain))}
            if kind == "review":
                levels.setdefault("config", {})["review_provider"] = "same"
            self.apply(kind, **levels)
            expected = values[start] if start < len(chain) else "native"
            with self.subTest(kind=kind, from_level=start):
                result = self.resolve(kind, **options)
                self.assertEqual(result.launch, expected)
                self.assertEqual(
                    result.launch_reason, "launch-cli" if expected == "cli" else "native")

    def test_every_level(self):
        self.walk("work", CHAINS["work"])
        self.walk("review", CHAINS["review"])
        self.walk("decide", ("type_", "project", "config"))

    def test_tasks_launch_applies_to_the_work_run_only(self):
        self.apply("decide", task={"launch": "cli"})
        self.assertEqual(self.resolve("decide").launch, "native")
        self.apply("review", task={"launch": "cli", "review_provider": "same"})
        self.assertEqual(self.resolve("review").launch, "native")

    def test_explicit_auto_stops_the_search(self):
        self.apply("work", task={"launch": "auto"}, config={"launch": "cli"})
        self.assertEqual(self.resolve().launch, "native")

    def test_rule_1_other_provider_beats_native(self):
        for orchestrator, provider in (("claude", "codex"), ("codex", "claude")):
            for kind in CHAINS:
                field = "review_provider" if kind == "review" else "provider"
                self.apply(kind, config={field: provider, "launch": "native"})
                result = self.resolve(kind, orchestrator)
                self.assertEqual((result.launch, result.launch_reason),
                                 ("cli", "provider-differs"))

    def test_rule_2_comes_before_rule_3(self):
        self.apply("work", config={"launch": "cli"}, workspaces=["api"])
        self.assertEqual(self.resolve("work", "codex").launch_reason, "launch-cli")

    def test_codex_work_with_a_workspace_uses_the_cli(self):
        for task in ({}, {"launch": "auto"}):
            self.apply("work", task=task, workspaces=["api"])
            self.assertEqual(self.line("work", "codex"),
                             "codex / default / default / cli (codex-workspace)")

    def test_codex_workspace_native_opt_in_at_every_level(self):
        for level in CHAINS["work"]:
            self.apply("work", workspaces=["api"], **{level: {"launch": "native"}})
            with self.subTest(level):
                self.assertEqual(self.line("work", "codex"),
                                 "codex / default / default / native (native)")

    def test_higher_auto_or_cli_beats_lower_native(self):
        chain = CHAINS["work"]
        for high in range(len(chain)):
            for low in range(high + 1, len(chain)):
                for value, reason in (("auto", "codex-workspace"), ("cli", "launch-cli")):
                    self.apply("work", workspaces=["api"], **{
                        chain[high]: {"launch": value}, chain[low]: {"launch": "native"}})
                    with self.subTest(high=chain[high], low=chain[low], value=value):
                        self.assertEqual(self.resolve("work", "codex").launch_reason, reason)

    def test_rule_3_only_for_codex_work_with_workspaces(self):
        self.apply("work")
        self.assertEqual(self.resolve("work", "codex").launch, "native")
        self.apply("work", workspaces=["api"])
        self.assertEqual(self.resolve("work", "claude").launch, "native")
        self.assertEqual(self.resolve("decide", "codex").launch, "native")
        self.assertEqual(self.resolve("review", "codex", worked="claude").launch, "native")

    def test_absent_or_null_workspaces_mean_none(self):
        self.task(workspaces=None)
        self.assertEqual(self.resolve("work", "codex").launch, "native")
        self.write(self.task_path(), "---\ntype: worker\n---\n")
        self.assertEqual(self.resolve("work", "codex").launch, "native")

    def test_block_style_workspaces_count(self):
        for text in ("workspaces:\n- api\n", "workspaces:\n  - api\n"):
            self.write(self.task_path(), "---\ntype: worker\n%s---\n" % text)
            self.assertEqual(
                self.resolve("work", "codex").launch_reason, "codex-workspace")

    def test_claude_native_models_and_efforts(self):
        for model in ("default", "fable", "opus", "sonnet", "haiku"):
            self.apply("work", task={"model": model, "launch": "native"})
            self.assertEqual(self.resolve().launch, "native", model)
        for model in ("opus[1m]", "claude-opus-5-5"):
            self.apply("work", task={"model": model, "launch": "native"})
            self.assertEqual(self.resolve().launch_reason, "native-model", model)
        self.apply("work", task={"claude": {"model": "something-new"}})
        self.assertEqual(self.resolve().launch_reason, "native-model")
        for effort in ("default", "low", "medium", "high", "xhigh", "max"):
            self.apply("work", task={"effort": effort})
            self.assertEqual(self.resolve().launch, "native", effort)

    def test_no_native_effort(self):
        for kind in CHAINS:
            levels = {"config": {"effort": "low", "review_provider": "same"}}
            self.apply(kind, **levels)
            self.assertEqual(self.resolve(kind, native_effort=False).launch_reason,
                             "native-effort")
            self.assertEqual(self.resolve(kind).launch, "native")
        self.apply("work")
        self.assertEqual(self.resolve(native_effort=False).launch, "native")

    def test_codex_native_takes_only_default(self):
        self.apply("work", task={"model": "gpt-1", "launch": "native"})
        self.assertEqual(self.resolve("work", "codex").launch_reason, "native-model")
        self.apply("work", task={"effort": "high", "launch": "native"})
        self.assertEqual(self.resolve("work", "codex").launch_reason, "native-effort")
        self.apply("work", task={"codex": {"model": "gpt-1", "effort": "high"}})
        self.assertEqual(self.resolve("work", "codex").launch_reason, "native-model")


if __name__ == "__main__":
    support.unittest.main()
