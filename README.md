# jinjo

A Jinja-like template engine for code and text generation, with

- **composable includes**: override blocks of an included template, no `extends` needed
- **explicit scopes**: values can deliberately leave loops and includes
- **one extension API**: every built-in tag is written against it, so your own tags are first-class
- **pluggable loading**: a loader is anything with `load(name)`: files, a dict, a DB query, a chain of variants

> **Status:** early design prototype (0.0.x). Syntax and API will change.
> jinjo is an independent project inspired by [Jinja](https://jinja.palletsprojects.com/).
> It is not a fork of Jinja and not affiliated with the Pallets project.

## A taste

```jinja
{% for case in cases %}
{% set last_case = case.name -> export %}
{% include "test_function" %}
{% block body %}
assert run({{ case.input }}) == {{ case.expected }}  # {{ loop.index }}/{{ loop.length }}
{% endblock %}
{% endinclude %}
{% endfor %}
# last case: {{ last_case }}
{% include "footer" ! %}
```

## Syntax overview

| Construct | Meaning |
|---|---|
| `{{ expr }}`, `{{ x \| upper }}` | output, filters as in Jinja |
| `{% if %}…{% elif %}…{% else %}…{% endif %}` | condition (creates no scope) |
| `{% for x in xs %}…{% else %}…{% endfor %}` | loop with `loop.index`, `loop.first`, `loop.last`, `loop.length`, `loop.parent` |
| `{% set x = v %}` | local variable |
| `{% set x = v -> parent %}` | also visible one scope up (after the loop, in the includer) |
| `{% set x = v -> export %}` | visible in all enclosing scopes |
| `{% include "t" %}{% block b %}…{% endblock %}{% endinclude %}` | include, overriding blocks of `t` |
| `{% include "t" ! %}` | `!` closes any body tag inline: include without overrides |
| `{% block b %}default{% endblock %}`, `{% block b ! %}` | overridable section (empty with `!`) |
| `{# comment #}`, `{%- … -%}` | comment, whitespace control |

A statement alone on its line leaves no empty line behind (like Jinja's
`trim_blocks` + `lstrip_blocks`). Undefined variables raise an error; use
`| default(...)`.

## Loading templates

By default templates come from the file system:

```python
from jinjo import Environment

env = Environment()  # relative to the current directory
env = Environment("templates")  # relative to ./templates
env.get_template("tests/module.j2").render(cases=cases)
```

Names are passed to the loader unchanged (also for nested includes) and are
relative to the loader's root, as in Jinja. A loader is anything with
`load(name) -> Source | None`, so names like `master:test_module` or
`client-3.5.2:test_module` mean whatever your loader makes of them:

```python
from jinjo import ChoiceLoader, FileSystemLoader, FunctionLoader, JinjaLoader, TemplateNotFound

env = Environment(JinjaLoader(my_existing_jinja_loader))  # reuse any jinja2 loader
env = Environment(FunctionLoader(lambda name: db.fetch(name)))  # str or None


def client_loader(name):
    if not name.startswith("client-"):
        return None  # not mine: ask the next loader
    text = db.fetch(name)
    if text is None:
        raise TemplateNotFound(name)  # mine, but missing: stop here
    return text


# chain of responsibility: each loader checks whether it is responsible
env = Environment(ChoiceLoader(FunctionLoader(client_loader), FileSystemLoader("templates")))
```

The loader is asked on every `get_template` (so changes in a DB show up), parsing
is cached per source text, and within one render each name is loaded only once.

## Converting Jinja templates

```bash
pip install 'jinjo[convert]'
jinjo convert templates/ --out converted/ --trim-blocks --keep-trailing-newline
```

The converter keeps your template text and only changes what differs in jinjo
(e.g. `{% include "x" %}` becomes `{% include "x" ! %}`). It reports everything
jinjo cannot handle yet, per file with line numbers, plus a summary by kind:
run it over a template collection to see what is missing. Only templates without
errors are written. Pass `--trim-blocks` / `--keep-trailing-newline` if your
Jinja environment used these options, so whitespace differences are judged
correctly.

## Writing a tag

```python
from jinjo import BUILTIN_TAGS, Environment, tag


@tag("indent", args="width:expr", body=True)
def indent(node, ctx):
    pad = " " * ctx.eval(node.args.width)
    lines = ctx.render(node.body).splitlines(keepends=True)
    return "".join(pad + line if line.strip() else line for line in lines)


env = Environment(loader, tags=[*BUILTIN_TAGS, indent])
```

The parser reads the argument grammar (`name:ident`, `name:expr`, `'literal'`,
optional parts in `[...]`) and reports errors with template name and line.

## Development

```bash
uv sync --all-extras
git config core.hooksPath .githooks   # once: run the CI checks before every commit
uv run pytest
uv run python examples/pytest_module.py
```

Design decisions and open questions: [docs/design.md](https://github.com/jinjo-project/jinjo/blob/main/docs/design.md).

## License

[Apache License 2.0](https://github.com/jinjo-project/jinjo/blob/main/LICENSE). See [NOTICE](https://github.com/jinjo-project/jinjo/blob/main/NOTICE) for attribution.
The name "jinjo" is not licensed for use by derived products.
