"""Demo: generating a pytest module - the Jinja pain points, solved with the sketch."""

from jinjo import BUILTIN_TAGS, ChoiceLoader, DictLoader, Environment, tag


# A user extension: 5 lines, same API as the built-ins.
@tag("indent", args="width:expr", body=True)
def indent(node, ctx):
    pad = " " * ctx.eval(node.args.width)
    lines = ctx.render(node.body).splitlines(keepends=True)
    return "".join(pad + line if line.strip() else line for line in lines)


default = DictLoader(
    {
        "test_module": """\
{# generated test module #}
import pytest

{% for case in cases %}
{% set last_case = case.name -> export %}
{% include "test_function" %}
{% block body %}
result = run({{ case.input }})
assert result == {{ case.expected }}  # case {{ loop.index }}/{{ loop.length }}
{% endblock %}
{% endinclude %}

{% endfor %}
# last case (exported out of the loop): {{ last_case }}
{% include "footer" ! %}
""",
        "test_function": """\
def test_{{ case.name }}():
{% indent 4 %}
{% block setup %}
# no setup
{% endblock %}
{% block body %}
pass
{% endblock %}
{% endindent %}
""",
        "footer": "# footer (default): {{ cases | length }} cases, last: {{ last_case }}\n",
    },
    prefix="default:",
)
# a variant only overrides what differs; anything else falls back to the defaults
prod = DictLoader(
    {"footer": "# footer (PROD variant): {{ cases | length }} cases\n"}, prefix="prod:"
)

cases = [
    {"name": "adds", "input": "1, 2", "expected": 3},
    {"name": "negative", "input": "-1, -2", "expected": -3},
]
tags = [*BUILTIN_TAGS, indent]

for label, loader in [("default", default), ("prod -> default", ChoiceLoader(prod, default))]:
    env = Environment(loader, tags=tags)
    print(f"===== {label} =====")
    print(env.get_template("test_module").render(cases=cases))
