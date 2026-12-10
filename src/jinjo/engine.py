"""jinjo core: lexer, generic parser, scope, interpreter, template store.

Early design prototype, not production code. Goal: check whether ONE small
extension API is enough to build all built-in tags (set, if, for, include, block).

Core ideas
  * The AST has only three node kinds: Text, Output, Tag (+ Section for else/elif).
  * A tag *declares* its shape (args grammar, body, sections); the parser does the work.
  * Rendering is an interpreter: a tag is just render(node, ctx) -> str.
  * Scope is a public API (child scopes, assign with local/parent/export),
    not hidden compiler magic.
  * Any tag with a body can be closed inline with '!': {% include "x" ! %}.
  * Templates come from a Loader: anything with load(name) -> Source | None.
"""

from __future__ import annotations

import ast
import operator as op
import re
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


# ---------------------------------------------------------------- errors
class TemplateError(Exception):
    pass


class TemplateSyntaxError(TemplateError):
    def __init__(self, msg: str, name: str, line: int):
        super().__init__(f"{name}:{line}: {msg}")


class UndefinedError(TemplateError):
    pass


class TemplateNotFound(TemplateError):
    def __init__(self, name: str, detail: str = ""):
        super().__init__(f"template '{name}' not found" + (f" ({detail})" if detail else ""))
        self.name = name


class _Undefined:
    def __repr__(self):
        return "UNDEFINED"


UNDEFINED = _Undefined()


# ---------------------------------------------------------------- AST
class Args(dict):
    """Parsed tag arguments; access as node.args.name."""

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key) from None


@dataclass
class Expr:
    src: str
    node: ast.AST
    template: str
    line: int

    def evaluate(self, ctx: Context) -> Any:
        try:
            return _ev(self.node, ctx)
        except TemplateError as e:
            raise TemplateError(f"{self.template}:{self.line}: {e}") from None
        except Exception as e:
            raise TemplateError(
                f"{self.template}:{self.line}: {type(e).__name__}: {e} in '{self.src.strip()}'"
            ) from e


@dataclass
class Text:
    value: str


@dataclass
class Output:
    expr: Expr
    line: int


@dataclass
class Section:
    name: str
    args: Args
    body: list
    line: int


@dataclass
class Tag:
    name: str
    args: Args
    body: list
    sections: list[Section]
    line: int


Node = Text | Output | Tag


# ---------------------------------------------------------------- extension API
@dataclass
class TagSpec:
    name: str
    render: Callable[[Tag, Context], str | None]
    args: str = ""  # e.g. "target:ident 'in' iter:expr"
    body: bool = False  # has {% end<name> %}
    sections: dict[str, str] = field(
        default_factory=dict
    )  # separators like else/elif -> args grammar
    check: Callable[[Tag], str | None] | None = None  # parse-time validation, returns error msg


def tag(name: str, **kw) -> Callable[[Callable], TagSpec]:
    """Decorator: turns a render function into a TagSpec."""
    return lambda fn: TagSpec(name, fn, **kw)


_GRAMMAR_PART = re.compile(r"'([^']*)'|(\w+):(ident|expr)|(\[)|(\])")


def _compile_grammar(spec: str) -> re.Pattern:
    parts = []
    for m in _GRAMMAR_PART.finditer(spec):
        literal, name, kind, opt_open, opt_close = m.groups()
        if opt_open:
            parts.append("(?:")
        elif opt_close:
            parts.append(")?")
        elif literal is not None:
            esc = re.escape(literal)
            parts.append(rf"\b{esc}\b" if literal.isidentifier() else esc)
        elif kind == "ident":
            parts.append(rf"(?P<{name}>[A-Za-z_]\w*)")
        else:
            parts.append(rf"(?P<{name}>.+?)")
    return re.compile(r"\s*" + r"\s*".join(parts) + r"\s*\Z", re.S)


# ---------------------------------------------------------------- lexer
_TOKEN = re.compile(
    r"\{\{(?P<ol>-?)(?P<out>.*?)(?P<or>-?)\}\}"
    r"|\{%(?P<tl>-?)\s*(?P<tag>\w+)(?P<args>.*?)(?P<tr>-?)%\}"
    r"|\{#(?P<comment>.*?)#\}",
    re.S,
)


def tokenize(source: str):
    """Yields ('text', s, line) / ('out', src, line) / ('tag', name, args, line).

    Whitespace like Jinja with trim_blocks + lstrip_blocks (sensible for code
    generation): a statement alone on its line leaves no empty line behind.
    """
    pos, line, strip_next, drop_newline = 0, 1, False, False
    for m in _TOKEN.finditer(source):
        text = source[pos : m.start()]
        statement = m.group("out") is None
        if strip_next:
            text = text.lstrip()
        elif drop_newline and text.startswith("\n"):
            text = text[1:]
        if m.group("ol") or m.group("tl"):
            text = text.rstrip()
        elif statement:
            text = re.sub(r"(^|\n)[ \t]+\Z", r"\1", text)
        if text:
            yield ("text", text, line)
        line += source.count("\n", pos, m.start())
        if not statement:
            yield ("out", m.group("out"), line)
        elif m.group("tag"):
            yield ("tag", m.group("tag"), m.group("args"), line)
        strip_next = bool(m.group("or") or m.group("tr"))
        drop_newline = statement
        line += m.group(0).count("\n")
        pos = m.end()
    tail = source[pos:]
    if strip_next:
        tail = tail.lstrip()
    elif drop_newline and tail.startswith("\n"):
        tail = tail[1:]
    if tail:
        yield ("text", tail, line)


# ---------------------------------------------------------------- parser (generic!)
class Parser:
    def __init__(self, env: Environment, source: str, name: str):
        self.env, self.name = env, name
        self.toks = list(tokenize(source))
        self.i = 0

    def parse(self) -> list:
        nodes, _ = self._until(set(), None)
        return nodes

    def _until(self, stops: set[str], opener: tuple[str, int] | None):
        nodes: list[Node] = []
        while self.i < len(self.toks):
            t = self.toks[self.i]
            self.i += 1
            if t[0] == "text":
                nodes.append(Text(t[1]))
            elif t[0] == "out":
                nodes.append(Output(self._expr(t[1], t[2]), t[2]))
            else:
                _, name, argsrc, line = t
                if name in stops:
                    return nodes, (name, argsrc, line)
                spec = self.env.tags.get(name)
                if spec is None:
                    hint = f" (expected {' or '.join(sorted(stops))})" if stops else ""
                    raise TemplateSyntaxError(f"unknown tag '{name}'{hint}", self.name, line)
                nodes.append(self._tag(spec, argsrc, line))
        if opener:
            raise TemplateSyntaxError(
                f"'{opener[0]}' opened here is never closed (expected 'end{opener[0]}')",
                self.name,
                opener[1],
            )
        return nodes, None

    def _tag(self, spec: TagSpec, argsrc: str, line: int) -> Tag:
        self_closing = argsrc.rstrip().endswith("!")
        if self_closing:
            if not spec.body:
                raise TemplateSyntaxError(
                    f"'{spec.name}' has no body, '!' is not allowed", self.name, line
                )
            argsrc = argsrc.rstrip()[:-1]
        args = self._args(spec.args, argsrc, line, spec.name)
        node = Tag(spec.name, args, [], [], line)
        if spec.body and not self_closing:
            end = "end" + spec.name
            stops = {end, *spec.sections}
            node.body, stop = self._until(stops, (spec.name, line))
            while stop[0] != end:
                sname, sargs, sline = stop
                sbody, nxt = self._until(stops, (spec.name, line))
                node.sections.append(
                    Section(
                        sname, self._args(spec.sections[sname], sargs, sline, sname), sbody, sline
                    )
                )
                stop = nxt
            if stop[1].strip():
                raise TemplateSyntaxError(f"'{end}' takes no arguments", self.name, stop[2])
        if spec.check and (msg := spec.check(node)):
            raise TemplateSyntaxError(msg, self.name, line)
        return node

    def _args(self, grammar: str, src: str, line: int, tagname: str) -> Args:
        m = self.env._grammar(grammar).match(src)
        if not m:
            raise TemplateSyntaxError(
                f"bad arguments for '{tagname}': '{src.strip()}' "
                f"(expected: {grammar or 'no arguments'})",
                self.name,
                line,
            )
        kinds = {n: k for _, n, k, _, _ in _GRAMMAR_PART.findall(grammar) if n}
        return Args(
            {
                n: (self._expr(v, line) if kinds[n] == "expr" and v is not None else v)
                for n, v in m.groupdict().items()
            }
        )

    def _expr(self, src: str, line: int) -> Expr:
        try:
            node = ast.parse(src.strip(), mode="eval").body
        except SyntaxError as e:
            raise TemplateSyntaxError(
                f"invalid expression '{src.strip()}': {e.msg}", self.name, line
            ) from None
        return Expr(src, node, self.name, line)


# ---------------------------------------------------------------- scope (public API)
class Scope:
    def __init__(self, parent: Scope | None = None, vars: dict | None = None):
        self.parent, self.vars = parent, dict(vars or {})

    def lookup(self, name: str) -> Any:
        s: Scope | None = self
        while s is not None:
            if name in s.vars:
                return s.vars[name]
            s = s.parent
        raise UndefinedError(f"'{name}' is undefined")

    def get(self, name: str, default: Any = None) -> Any:
        try:
            return self.lookup(name)
        except UndefinedError:
            return default

    TARGETS = ("local", "parent", "export")

    def assign(self, name: str, value: Any, target: str = "local") -> None:
        """local:  visible here and in everything rendered below
        parent: additionally one scope up (e.g. after the loop / in the includer)
        export: in all enclosing scopes up to the render root"""
        remaining = {"local": 1, "parent": 2, "export": -1}[target]  # -1 = unlimited
        s = self
        while remaining != 0:
            s.vars[name] = value
            remaining -= 1
            # the outermost scope holds the env globals and is never written
            if s.parent is None or s.parent.parent is None:
                break
            s = s.parent


# ---------------------------------------------------------------- runtime
class Context:
    def __init__(self, env: Environment, scope: Scope, template_name: str):
        self.env, self.scope, self.template_name = env, scope, template_name
        self.blocks: dict = {}
        self._loaded: dict[str, Template] = {}

    def eval(self, expr: Expr) -> Any:
        return expr.evaluate(self)

    def render(self, nodes: list) -> str:
        out = []
        for n in nodes:
            if isinstance(n, Text):
                out.append(n.value)
            elif isinstance(n, Output):
                out.append(self.env.finalize(self.eval(n.expr)))
            else:
                try:
                    r = self.env.tags[n.name].render(n, self)
                except TemplateError:
                    raise
                except Exception as e:
                    raise TemplateError(f"{self.template_name}:{n.line}: in '{n.name}': {e}") from e
                if r:
                    out.append(r)
        return "".join(out)

    @contextmanager
    def child_scope(self, **vars):
        parent = self.scope
        self.scope = Scope(parent, vars)
        try:
            yield self.scope
        finally:
            self.scope = parent

    @contextmanager
    def swap(self, **attrs):
        old = {k: getattr(self, k) for k in attrs}
        for k, v in attrs.items():
            setattr(self, k, v)
        try:
            yield
        finally:
            for k, v in old.items():
                setattr(self, k, v)

    def load(self, name: str) -> Template:
        if name not in self._loaded:
            self._loaded[name] = self.env.get_template(name)
        return self._loaded[name]


_BIN = {
    ast.Add: op.add,
    ast.Sub: op.sub,
    ast.Mult: op.mul,
    ast.Div: op.truediv,
    ast.FloorDiv: op.floordiv,
    ast.Mod: op.mod,
    ast.Pow: op.pow,
}
_CMP = {
    ast.Eq: op.eq,
    ast.NotEq: op.ne,
    ast.Lt: op.lt,
    ast.LtE: op.le,
    ast.Gt: op.gt,
    ast.GtE: op.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: op.is_,
    ast.IsNot: op.is_not,
}


def _ev(n: ast.AST, ctx: Context) -> Any:
    """Python expression syntax, but a restricted evaluator (no private attrs, no arbitrary calls).
    `x | f` and `x | f(a)` are filters, as in Jinja."""
    match n:
        case ast.Constant():
            return n.value
        case ast.Name():
            return ctx.scope.lookup(n.id)
        case ast.Attribute():
            if n.attr.startswith("_"):
                raise TemplateError(f"access to private attribute '{n.attr}' is not allowed")
            obj = _ev(n.value, ctx)
            if isinstance(obj, dict) and n.attr in obj:
                return obj[n.attr]
            return getattr(obj, n.attr)
        case ast.Subscript():
            return _ev(n.value, ctx)[_ev(n.slice, ctx)]
        case ast.BinOp(op=ast.BitOr()):
            return _filter(n.left, n.right, ctx)
        case ast.BinOp() if type(n.op) in _BIN:
            return _BIN[type(n.op)](_ev(n.left, ctx), _ev(n.right, ctx))
        case ast.UnaryOp(op=ast.Not()):
            return not _ev(n.operand, ctx)
        case ast.UnaryOp(op=ast.USub()):
            return -_ev(n.operand, ctx)
        case ast.UnaryOp(op=ast.UAdd()):
            return +_ev(n.operand, ctx)
        case ast.Slice():
            return slice(*(None if x is None else _ev(x, ctx) for x in (n.lower, n.upper, n.step)))
        case ast.BoolOp(op=ast.And()):
            v = True
            for x in n.values:
                if not (v := _ev(x, ctx)):
                    return v
            return v
        case ast.BoolOp(op=ast.Or()):
            v = False
            for x in n.values:
                if v := _ev(x, ctx):
                    return v
            return v
        case ast.Compare():
            left = _ev(n.left, ctx)
            for o, c in zip(n.ops, n.comparators, strict=True):
                right = _ev(c, ctx)
                if not _CMP[type(o)](left, right):
                    return False
                left = right
            return True
        case ast.IfExp():
            return _ev(n.body, ctx) if _ev(n.test, ctx) else _ev(n.orelse, ctx)
        case ast.List() | ast.Tuple():
            vals = [_ev(e, ctx) for e in n.elts]
            return vals if isinstance(n, ast.List) else tuple(vals)
        case ast.Dict():
            if any(k is None for k in n.keys):
                raise TemplateError("'**' in dict literals is not supported")
            return {_ev(k, ctx): _ev(v, ctx) for k, v in zip(n.keys, n.values, strict=True) if k}
        case ast.Call(func=ast.Name(id=fname)) if fname in ctx.env.functions:
            return ctx.env.functions[fname](
                *[_ev(a, ctx) for a in n.args], **_kwargs(n.keywords, ctx)
            )
    raise TemplateError(f"unsupported expression '{ast.unparse(n)}'")


def _kwargs(keywords: list[ast.keyword], ctx: Context) -> dict[str, Any]:
    out = {}
    for k in keywords:
        if k.arg is None:
            raise TemplateError("'**' arguments are not supported")
        out[k.arg] = _ev(k.value, ctx)
    return out


def _filter(left: ast.AST, right: ast.AST, ctx: Context) -> Any:
    match right:
        case ast.Name(id=name):
            args, kwargs = [], {}
        case ast.Call(func=ast.Name(id=name)):
            args = [_ev(a, ctx) for a in right.args]
            kwargs = _kwargs(right.keywords, ctx)
        case _:
            raise TemplateError(f"invalid filter '{ast.unparse(right)}'")
    fn = ctx.env.filters.get(name)
    if fn is None:
        raise TemplateError(f"unknown filter '{name}'")
    try:
        value = _ev(left, ctx)
    except UndefinedError:
        if not getattr(fn, "accepts_undefined", False):
            raise
        value = UNDEFINED
    return fn(value, *args, **kwargs)


# ---------------------------------------------------------------- store + environment
@dataclass(frozen=True)
class Source:
    text: str
    origin: str  # shown in error messages; also the parse-cache key together with the text


class Loader(Protocol):
    """Anything that can fetch a template by name.

    Return a Source if you have it, None if the name is not yours (in a ChoiceLoader
    the next loader is asked), or raise TemplateNotFound if the name is yours but the
    template does not exist (the search stops there).
    """

    def load(self, name: str) -> Source | None: ...


class DictLoader:
    def __init__(self, templates: dict[str, str], prefix: str = ""):
        self.templates, self.prefix = templates, prefix

    def load(self, name: str) -> Source | None:
        text = self.templates.get(name)
        return None if text is None else Source(text, self.prefix + name)


class FileSystemLoader:
    def __init__(self, root: str | Path, encoding: str = "utf-8"):
        self.root, self.encoding = Path(root).resolve(), encoding

    def load(self, name: str) -> Source | None:
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            return None
        return Source(path.read_text(self.encoding), str(path))


class FunctionLoader:
    """Wraps any function name -> text (or Source, or None): a DB query, an HTTP call, ..."""

    def __init__(self, fn: Callable[[str], str | Source | None]):
        self.fn = fn

    def load(self, name: str) -> Source | None:
        result = self.fn(name)
        return Source(result, name) if isinstance(result, str) else result


class ChoiceLoader:
    """Chain of responsibility: asks each loader in order, the first Source wins.

    A loader that returns None is not responsible; one that raises TemplateNotFound
    is responsible and stops the search.
    """

    def __init__(self, *loaders: Loader):
        self.loaders = loaders

    def load(self, name: str) -> Source | None:
        for loader in self.loaders:
            if (source := loader.load(name)) is not None:
                return source
        return None


class JinjaLoader:
    """Use an existing jinja2 loader with jinjo, e.g. a custom one you already have.

    Needs Jinja2. The loader gets a plain jinja2.Environment unless you pass one.
    """

    def __init__(self, loader: Any, environment: Any = None):
        self.loader, self.environment = loader, environment

    def load(self, name: str) -> Source | None:
        import jinja2

        if self.environment is None:
            self.environment = jinja2.Environment()
        try:
            text, filename, _uptodate = self.loader.get_source(self.environment, name)
        except jinja2.TemplateNotFound:
            return None
        return Source(text, filename or name)


class Template:
    def __init__(self, env: Environment, nodes: list, name: str):
        self.env, self.nodes, self.name = env, nodes, name

    def render(self, **vars) -> str:
        root = Scope(Scope(None, self.env.globals), vars)
        return self.render_into(Context(self.env, root, self.name))

    def render_into(self, ctx: Context) -> str:
        with ctx.swap(template_name=self.name):
            return ctx.render(self.nodes)


class Environment:
    def __init__(
        self,
        loader: Loader | str | Path | None = None,
        tags=None,
        filters=None,
        functions=None,
        globals=None,
    ):
        """loader: a Loader, or a directory (str/Path) for a FileSystemLoader.
        Default: FileSystemLoader on the current working directory.
        tags/filters: None = the built-ins. To extend them, pass e.g.
        tags=[*BUILTIN_TAGS, my_tag]."""
        from .std_tags import BUILTIN_FILTERS, BUILTIN_TAGS  # std_tags imports this module

        if loader is None:
            loader = FileSystemLoader(Path.cwd())
        elif isinstance(loader, (str, Path)):
            loader = FileSystemLoader(loader)
        self.loader: Loader = loader
        self.tags: dict[str, TagSpec] = {
            t.name: t for t in (BUILTIN_TAGS if tags is None else tags)
        }
        self.filters = dict(BUILTIN_FILTERS if filters is None else filters)
        self.functions = dict(functions or {})
        # true/false/none as in Jinja (True/False/None work as well)
        self.globals = {"true": True, "false": False, "none": None, **(globals or {})}
        self._grammars: dict[str, re.Pattern] = {}
        self._cache: dict[Source, Template] = {}

    def _grammar(self, spec: str) -> re.Pattern:
        if spec not in self._grammars:
            self._grammars[spec] = _compile_grammar(spec)
        return self._grammars[spec]

    def get_template(self, name: str) -> Template:
        """Asks the loader every time (templates may change, e.g. in a DB); parsing is
        cached per (origin, text). Within one render each name is loaded only once."""
        source = self.loader.load(name)
        if source is None:
            raise TemplateNotFound(name)
        if source not in self._cache:
            self._cache[source] = self.from_string(source.text, source.origin)
        return self._cache[source]

    def from_string(self, source: str, name: str = "<string>") -> Template:
        return Template(self, Parser(self, source, name).parse(), name)

    @staticmethod
    def finalize(value: Any) -> str:
        if value is UNDEFINED:
            raise UndefinedError("rendering an undefined value")
        return "" if value is None else str(value)
