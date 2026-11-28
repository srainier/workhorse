"""Subagent type lookup through the project, user and built-in layers (spec section 7.1)."""
import os

from .errors import HarnessError, show
from .files import MissingFile, Source
from .locations import SLUG

LAYERS = ("project", "user", "builtin")
_PREFIX = {"project": "project:", "user": "data:", "builtin": "harness:"}


def find_type(job, harness_repo, name, where):
    """Find type `name` (optionally "layer:name"). `where` names the file and field that
    asked for it. Returns (type_file in prefix form, frontmatter)."""
    if not isinstance(name, str):
        raise HarnessError("%s: %s is not a type name" % (where, show(name)))
    layers = LAYERS
    bare = name
    if ":" in name:
        layer, bare = name.split(":", 1)
        if layer not in LAYERS:
            raise HarnessError(
                "%s: %s: a type can be qualified only with builtin:, user: or project:"
                % (where, show(name))
            )
        layers = (layer,)
    if not SLUG.fullmatch(bare):
        raise HarnessError("%s: %s is not a valid type name" % (where, show(name)))
    filename = bare + ".md"
    for layer in layers:
        label = "%stypes/%s" % (_PREFIX[layer], filename)
        if layer == "project":
            source = job.project_source(label, "types", filename)
        else:
            base = job.data_root if layer == "user" else harness_repo
            source = Source(label, path=os.path.join(base, "types", filename))
            # A dangling link in a user layer is a broken type, not an absent one.
            if os.path.islink(source.path) and not os.path.exists(source.path):
                raise HarnessError("%s: broken symlink" % label)
        try:
            return label, source.read_frontmatter()
        except MissingFile:
            continue
    searched = "the %s layer" % layers[0] if len(layers) == 1 else (
        "the project, user or built-in layers"
    )
    raise HarnessError("%s: no type %s in %s" % (where, show(name), searched))
