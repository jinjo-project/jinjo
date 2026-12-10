"""Convert Jinja templates to jinjo and report what cannot be converted (yet).

Strategy: the source text is kept and only changed where jinjo differs
(e.g. ``{% include "x" %}`` -> ``{% include "x" ! %}``), so formatting and
comments survive and a diff shows only real changes. Jinja's own parser checks
the template and finds constructs jinjo does not support yet, with line numbers.
Finally jinjo parses the result as a safety net.

Requires Jinja2 (``pip install jinjo[convert]``).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from .engine import Environment, TemplateSyntaxError

ERROR, WARNING = "error", "warning"
LOOP_ATTRS = {"index", "index0", "first", "last", "length"}


@dataclass(frozen=True)
class Issue:
    line: int
    severity: str  # error: output would fail or behave wrongly; warning: may behave differently
    kind: str  # short, stable id, used for the summary
    message: str


@dataclass
class ConversionResult:
    name: str
    text: str
    issues: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(i.severity == ERROR for i in self.issues)


def convert(
    source: str,
    name: str = "<string>",
    *,
    jinja_env: Any = None,
    jinjo_env: Environment | None = None,
) -> ConversionResult:
    """Convert one Jinja template.

    jinja_env: the jinja2.Environment the template was written for (extensions,
               trim_blocks/lstrip_blocks). Default: a plain jinja2.Environment().
    jinjo_env: the target environment (its filters/functions count as available).
    """
    import jinja2

    jinja_env = jinja_env or jinja2.Environment()
    jinjo_env = jinjo_env or Environment()
    result = ConversionResult(name, source)
    try:
        tree = jinja_env.parse(source, name)
    except jinja2.TemplateSyntaxError as e:
        result.issues.append(
            Issue(e.lineno or 0, ERROR, "jinja-syntax", f"Jinja cannot parse: {e}")
        )
        return result

    result.text = _rewrite(source, result.issues)
    _analyze(tree, jinjo_env, result.issues)
    if _has_statements(source) and not (jinja_env.trim_blocks and jinja_env.lstrip_blocks):
        result.issues.append(
            Issue(
                0,
                WARNING,
                "whitespace",
                "jinjo always trims statement lines (like Jinja's trim_blocks + lstrip_blocks); "
                "whitespace around statements may differ",
            )
        )
    if source.endswith("\n") and not jinja_env.keep_trailing_newline:
        result.issues.append(
            Issue(
                source.count("\n"),
                WARNING,
                "trailing-newline",
                "Jinja drops the final newline here (keep_trailing_newline=False), jinjo keeps it",
            )
        )
    if result.ok:
        try:
            jinjo_env.from_string(result.text, name)
        except TemplateSyntaxError as e:
            line = int(m.group(1)) if (m := re.search(r":(\d+): ", str(e))) else 0
            result.issues.append(
                Issue(line, ERROR, "jinjo-syntax", f"converted template does not parse: {e}")
            )
    result.issues.sort(key=lambda i: (i.line, i.kind))
    return result


# ---------------------------------------------------------------- text rewrite
_TAG = re.compile(
    r"\{#.*?#\}"
    r"|\{%(?P<l>[-+]?)(?P<ws>\s*)(?P<name>\w+)(?P<args>.*?)(?P<r>[-+]?)%\}",
    re.S,
)
_INCLUDE = re.compile(
    r"^(?P<expr>.+?)(?P<missing>\s+ignore\s+missing)?(?P<ctx>\s+(?:with|without)\s+context)?$",
    re.S,
)


def _has_statements(source: str) -> bool:
    return any(m.group("name") for m in _TAG.finditer(source))


def _rewrite(source: str, issues: list[Issue]) -> str:
    out, pos = [], 0
    for m in _TAG.finditer(source):
        name = m.group("name")
        if name is None:  # comment
            continue
        line = source.count("\n", 0, m.start()) + 1
        left, right, args = m.group("l"), m.group("r"), m.group("args")
        new_args = args
        if "+" in (left, right):
            issues.append(
                Issue(
                    line, WARNING, "whitespace-plus", "'+' whitespace modifiers are not supported"
                )
            )
            left, right = left.replace("+", ""), right.replace("+", "")
        if name == "include":
            new_args = _rewrite_include(args, line, issues)
        elif name == "block":
            new_args = _rewrite_block(args, line, issues)
        elif name == "raw":
            issues.append(Issue(line, ERROR, "raw", "{% raw %} is not supported yet"))
        new = "{%" + left + m.group("ws") + name + new_args + right + "%}"
        if new != m.group(0):
            out.append(source[pos : m.start()])
            out.append(new)
            pos = m.end()
    out.append(source[pos:])
    return "".join(out)


def _rewrite_include(args: str, line: int, issues: list[Issue]) -> str:
    lead = args[: len(args) - len(args.lstrip())]
    trail = args[len(args.rstrip()) :]
    m = _INCLUDE.match(args.strip())
    if not m:
        return args
    expr = m.group("expr")
    if expr.startswith("["):
        issues.append(
            Issue(
                line,
                ERROR,
                "include-list",
                "including the first of several templates is not supported",
            )
        )
    if m.group("missing"):
        issues.append(
            Issue(line, ERROR, "include-ignore-missing", "'ignore missing' is not supported")
        )
    if m.group("ctx") and "without" in m.group("ctx"):
        issues.append(
            Issue(
                line,
                WARNING,
                "include-without-context",
                "'without context' is dropped: jinjo includes always see the current scope",
            )
        )
    return f"{lead or ' '}{expr} !{trail or ' '}"


def _rewrite_block(args: str, line: int, issues: list[Issue]) -> str:
    words = args.split()
    if "required" in words:
        issues.append(
            Issue(line, ERROR, "block-required", "'required' blocks are not supported yet")
        )
    if "scoped" in words or "required" in words:
        kept = [w for w in words if w not in ("scoped", "required")]
        trail = args[len(args.rstrip()) :] or " "
        return " " + " ".join(kept) + trail
    return args


# ---------------------------------------------------------------- AST analysis
def _iter(node) -> Iterator[Any]:
    yield node
    for child in node.iter_child_nodes():
        yield from _iter(child)


def _analyze(tree, jinjo_env: Environment, issues: list[Issue]) -> None:
    from jinja2 import nodes as n

    def add(node, severity: str, kind: str, message: str) -> None:
        issues.append(Issue(getattr(node, "lineno", 0) or 0, severity, kind, message))

    for node in _iter(tree):
        match node:
            case n.Extends():
                add(
                    node,
                    ERROR,
                    "extends",
                    "'extends' is not supported yet; use include with blocks",
                )
            case n.Macro():
                add(node, ERROR, "macro", "macros are not supported yet")
            case n.CallBlock():
                add(node, ERROR, "call-block", "{% call %} is not supported yet")
            case n.Import() | n.FromImport():
                add(node, ERROR, "import", "imports are not supported yet")
            case n.FilterBlock():
                add(node, ERROR, "filter-block", "{% filter %} blocks are not supported yet")
            case n.With():
                add(node, ERROR, "with", "{% with %} is not supported yet")
            case n.AssignBlock():
                add(node, ERROR, "set-block", "{% set x %}…{% endset %} is not supported yet")
            case n.Assign(target=n.NSRef()):
                add(
                    node,
                    ERROR,
                    "namespace",
                    "namespace() is not needed: use {% set x = … -> parent %} or -> export",
                )
            case n.Assign() if not isinstance(node.target, n.Name):
                add(node, ERROR, "set-unpack", "unpacking in {% set %} is not supported yet")
            case n.For():
                if not isinstance(node.target, n.Name):
                    add(node, ERROR, "for-unpack", "'for a, b in …' is not supported yet")
                if node.recursive:
                    add(node, ERROR, "for-recursive", "recursive loops are not supported")
                if node.test is not None:
                    add(node, ERROR, "for-if", "'for … if …' is not supported; use {% if %} inside")
            case n.ExprStmt():
                add(node, ERROR, "do", "{% do %} is not supported")
            case n.Continue() | n.Break():
                add(node, ERROR, "loop-controls", "break/continue are not supported")
            case n.ScopedEvalContextModifier() | n.EvalContextModifier():
                add(node, ERROR, "autoescape", "{% autoescape %} is not supported")
            case n.Test():
                hint = " (use | default(…))" if node.name == "defined" else ""
                add(node, ERROR, "test", f"tests like 'is {node.name}' are not supported yet{hint}")
            case n.Concat():
                add(node, ERROR, "concat", "'~' is not supported; use + (with | string if needed)")
            case n.CondExpr() if node.expr2 is None:
                add(node, ERROR, "if-without-else", "'a if b' needs an else in jinjo")
            case n.Call(node=n.Getattr()):
                add(
                    node,
                    ERROR,
                    "method-call",
                    "calls like x.y() (methods, imported macros) are not allowed",
                )
            case n.Call(node=n.Name(name=fname)) if fname not in {
                *jinjo_env.functions,
                "namespace",
            }:
                add(node, ERROR, "function", f"function '{fname}' is not available")
            case n.Filter() if node.name not in jinjo_env.filters:
                add(node, ERROR, "filter", f"filter '{node.name}' is not available")
            case n.Getattr() if node.attr.startswith("_"):
                add(node, ERROR, "private-attr", f"private attribute '{node.attr}' is not allowed")
            case n.Getattr(node=n.Name(name="loop")) if node.attr not in LOOP_ATTRS:
                add(node, ERROR, "loop-attr", f"loop.{node.attr} is not supported yet")
