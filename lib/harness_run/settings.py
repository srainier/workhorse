"""Provider-related fields: their values, where they may appear, and the native
capability table (spec sections 7.2, 7.4 and 7.7)."""
import re

from .errors import HarnessError, show

CLAUDE = "claude"
CODEX = "codex"
PROVIDERS = (CLAUDE, CODEX)
ORCHESTRATOR = "orchestrator"
OTHER = "other"
SAME = "same"
DEFAULT = "default"
KINDS = ("work", "review", "decide")

# Where a set of fields comes from.
DEFAULTS = "defaults"  # config.md or project.md `defaults`
TYPE = "type"
TASK = "task"
REVIEWER = "reviewer"

PROVIDER_VALUES = {
    DEFAULTS: (CLAUDE, CODEX, ORCHESTRATOR),
    TASK: (CLAUDE, CODEX, ORCHESTRATOR),
    TYPE: (CLAUDE, CODEX, ORCHESTRATOR, OTHER, SAME),
    REVIEWER: (CLAUDE, CODEX, ORCHESTRATOR, OTHER, SAME),
}
REVIEW_PROVIDER_VALUES = (OTHER, SAME, CLAUDE, CODEX)
REVIEW_PROVIDER_LEVELS = (DEFAULTS, TASK)
LAUNCH_VALUES = ("auto", "native", "cli")

EFFORTS = {
    CLAUDE: ("low", "medium", "high", "xhigh", "max"),
    CODEX: ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
}
FALLBACK_MODEL = {CLAUDE: "sonnet", CODEX: DEFAULT}
PROVIDER_NAMES = {CLAUDE: "Claude", CODEX: "Codex"}

_CLAUDE_MODEL = re.compile(r"(?:fable|opus|sonnet|haiku)(?:\[[^\]]*\])?|claude-.*")
_CODEX_MODEL = re.compile(r"(?:gpt-|codex-).*|o[0-9].*")
_WELL_FORMED = re.compile(r"[A-Za-z0-9._:/\[\]][A-Za-z0-9._:/\[\]-]{0,99}")

# What each orchestrator's spawn tool can pass natively (spec section 7.7).
NATIVE_MODELS = {
    CLAUDE: (DEFAULT, "fable", "opus", "sonnet", "haiku"),
    CODEX: (DEFAULT,),
}
NATIVE_EFFORTS = {
    CLAUDE: (DEFAULT,) + EFFORTS[CLAUDE],
    CODEX: (DEFAULT,),
}


def model_owner(model):
    """The provider a model name belongs to; None for `default` and unknown names."""
    if _CLAUDE_MODEL.fullmatch(model):
        return CLAUDE
    if _CODEX_MODEL.fullmatch(model):
        return CODEX
    return None


class Level:
    """The validated provider-related fields of one place, e.g. project `defaults`.

    `values` holds only the fields that are present. `label` names the file and `prefix`
    the position in it, so errors name both.
    """

    def __init__(self, kind, label, prefix, mapping):
        self.kind = kind
        self.label = label
        self.prefix = prefix
        self.values = {}
        self._validate(mapping)

    def get(self, field):
        return self.values.get(field)

    def block(self, provider):
        return self.values.get(provider, {})

    def where(self, field):
        return "%s: %s%s" % (self.label, self.prefix, field)

    def _fail(self, field, message):
        raise HarnessError("%s: %s" % (self.where(field), message))

    def _choice(self, field, value, allowed):
        if not isinstance(value, str) or value not in allowed:
            self._fail(field, "%s is not one of %s" % (show(value), ", ".join(allowed)))

    def _validate(self, mapping):
        for field, value in mapping.items():  # in file order: the first error wins
            if field == "provider":
                self._choice(field, value, PROVIDER_VALUES[self.kind])
            elif field == "review_provider":
                if self.kind not in REVIEW_PROVIDER_LEVELS:
                    self._fail(field, "this field is not allowed here")
                self._choice(field, value, REVIEW_PROVIDER_VALUES)
            elif field == "launch":
                self._choice(field, value, LAUNCH_VALUES)
            elif field == "model":
                self._flat_model(field, value)
            elif field == "effort":
                valid = (DEFAULT,) + EFFORTS[CLAUDE] + EFFORTS[CODEX]
                if not isinstance(value, str) or value not in valid:
                    self._fail(field, "%s is not a Claude or Codex effort" % show(value))
            elif field in PROVIDERS:
                self._provider_block(field, value)
            else:
                continue  # keys the harness does not define are ignored
            self.values[field] = value

    def _well_formed(self, field, value):
        if not isinstance(value, str) or not _WELL_FORMED.fullmatch(value):
            self._fail(
                field,
                "%s is not a well-formed model name (letters, digits and . _ - : / [ ], "
                'not starting with "-", at most 100 characters)' % show(value),
            )

    def _flat_model(self, field, value):
        if not isinstance(value, str) or (value != DEFAULT and model_owner(value) is None):
            self._fail(field, "%s is not a Claude or Codex model" % show(value))
        self._well_formed(field, value)

    def _provider_block(self, provider, block):
        if not isinstance(block, dict):
            self._fail(provider, "must be a map with model and effort, not %s" % show(block))
        for key, value in block.items():
            field = "%s.%s" % (provider, key if _WELL_FORMED.fullmatch(key) else "?")
            if key == "model":
                self._well_formed(field, value)
                owner = model_owner(value)
                if owner is not None and owner != provider:
                    self._fail(
                        field,
                        "%s is a %s model" % (show(value), PROVIDER_NAMES[owner]),
                    )
            elif key == "effort":
                valid = (DEFAULT,) + EFFORTS[provider]
                if not isinstance(value, str) or value not in valid:
                    self._fail(
                        field,
                        "%s is not a %s effort" % (show(value), PROVIDER_NAMES[provider]),
                    )
            else:
                self._fail(provider, "unknown key %s (only model and effort)" % show(key))
