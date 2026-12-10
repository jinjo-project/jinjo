"""All built-in tags, written against the SAME public API any extension would use."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .engine import UNDEFINED, Scope, Tag, Text, tag


def _check_set(node):
    if node.args.target not in (None, *Scope.TARGETS):
        return f"unknown target '{node.args.target}' (expected one of: {', '.join(Scope.TARGETS)})"


@tag("set", args="name:ident '=' value:expr ['->' target:ident]", check=_check_set)
def set_(node, ctx):
    ctx.scope.assign(node.args.name, ctx.eval(node.args.value), node.args.target or "local")


@tag("if", args="cond:expr", body=True, sections={"elif": "cond:expr", "else": ""})
def if_(node, ctx):
    # deliberately no child scope: a `set` inside `if` stays visible afterwards
    if ctx.eval(node.args.cond):
        return ctx.render(node.body)
    for s in node.sections:
        if s.name == "else" or ctx.eval(s.args.cond):
            return ctx.render(s.body)
    return ""


@dataclass
class Loop:
    index0: int
    length: int
    parent: Any = None

    @property
    def index(self):
        return self.index0 + 1

    @property
    def first(self):
        return self.index0 == 0

    @property
    def last(self):
        return self.index0 == self.length - 1


def _check_for(node):
    if [s.name for s in node.sections] not in ([], ["else"]):
        return "'for' allows at most one 'else'"


@tag("for", args="target:ident 'in' iter:expr", body=True, sections={"else": ""}, check=_check_for)
def for_(node, ctx):
    items = list(ctx.eval(node.args.iter))
    if not items:
        return "".join(ctx.render(s.body) for s in node.sections)
    parent_loop = ctx.scope.get("loop")
    out = []
    for i, item in enumerate(items):
        with ctx.child_scope(**{node.args.target: item, "loop": Loop(i, len(items), parent_loop)}):
            out.append(ctx.render(node.body))
    return "".join(out)


def _check_include(node):
    for n in node.body:
        if isinstance(n, Text) and not n.value.strip():
            continue
        if not (isinstance(n, Tag) and n.name == "block"):
            return "only {% block %} tags are allowed directly inside 'include'"


@tag("include", args="template:expr", body=True, check=_check_include)
def include(node, ctx):
    """{% include "x" %}...{% endinclude %}  or short  {% include "x" ! %}
    The body may only contain {% block %} overrides. The included template sees
    everything visible here (incl. loop). Each override remembers the block
    context of the include site, so nesting works."""
    tpl = ctx.load(ctx.eval(node.args.template))
    overrides = {n.args.name: (n.body, ctx.blocks) for n in node.body if isinstance(n, Tag)}
    with ctx.child_scope(), ctx.swap(blocks=overrides):
        return tpl.render_into(ctx)


@tag("block", args="name:ident", body=True)
def block(node, ctx):
    override = ctx.blocks.get(node.args.name)
    if override is None:
        with ctx.child_scope():
            return ctx.render(node.body)
    body, site_blocks = override
    with ctx.child_scope(), ctx.swap(blocks=site_blocks):
        return ctx.render(body)


def default(value, fallback=""):
    return fallback if value is UNDEFINED or value is None else value


default.accepts_undefined = True  # type: ignore[attr-defined]

BUILTIN_TAGS = [set_, if_, for_, include, block]


def _indent(value, width=4, first=False, blank=False):
    """Like Jinja's indent filter."""
    pad = " " * width if isinstance(width, int) else str(width)
    lines = str(value).splitlines(keepends=True)
    out = []
    for i, line in enumerate(lines):
        if (i == 0 and not first) or (not blank and not line.strip()):
            out.append(line)
        else:
            out.append(pad + line)
    return "".join(out)


def _sort(value, reverse=False, attribute=None):
    if attribute is None:
        return sorted(value, reverse=reverse)
    return sorted(
        value,
        key=lambda x: x[attribute] if isinstance(x, dict) else getattr(x, attribute),
        reverse=reverse,
    )


def _unique(value):
    seen, out = set(), []
    for item in value:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


BUILTIN_FILTERS: dict[str, Callable[..., Any]] = {
    # strings
    "upper": lambda v: str(v).upper(),
    "lower": lambda v: str(v).lower(),
    "title": lambda v: str(v).title(),
    "capitalize": lambda v: str(v).capitalize(),
    "trim": lambda v, chars=None: str(v).strip(chars),
    "replace": lambda v, old, new, count=-1: str(v).replace(old, new, count),
    "indent": _indent,
    "format": lambda v, *args, **kw: str(v) % (kw or args),
    "string": str,
    "tojson": lambda v, indent=None: json.dumps(v, indent=indent),
    # numbers
    "int": lambda v, default=0: _convert(int, v, default),
    "float": lambda v, default=0.0: _convert(float, v, default),
    "abs": abs,
    "round": lambda v, precision=0, method="common": round(v, precision),
    # sequences
    "length": len,
    "count": len,
    "first": lambda v: next(iter(v)),
    "last": lambda v: list(v)[-1],
    "list": list,
    "join": lambda v, sep="": sep.join(map(str, v)),
    "reverse": lambda v: v[::-1] if isinstance(v, str) else list(reversed(list(v))),
    "sort": _sort,
    "unique": _unique,
    "min": min,
    "max": max,
    "sum": sum,
    "items": lambda d: list(d.items()),
    "dictsort": lambda d: sorted(d.items()),
    # undefined handling
    "default": default,
    "d": default,
}


def _convert(type_, value, fallback):
    try:
        return type_(value)
    except (TypeError, ValueError):
        return fallback
