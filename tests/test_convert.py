import pytest

jinja2 = pytest.importorskip("jinja2")

from jinjo import DictLoader, Environment, JinjaLoader  # noqa: E402
from jinjo.cli import main  # noqa: E402
from jinjo.convert import convert  # noqa: E402

TRIM = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)


def kinds(result):
    return {i.kind for i in result.issues}


# ---------------------------------------------------------------- rewrites
@pytest.mark.parametrize(
    ("jinja", "jinjo"),
    [
        ("{% include 'a' %}", "{% include 'a' ! %}"),
        ("{%- include 'a' -%}", "{%- include 'a' ! -%}"),
        ("{% include 'a' with context %}", "{% include 'a' ! %}"),
        ("{% include name ~ '.j2' if x else 'b' %}", None),  # '~' -> error, see below
        ("{% block b scoped %}x{% endblock %}", "{% block b %}x{% endblock %}"),
        ("{# {% include 'a' %} #}", "{# {% include 'a' %} #}"),  # comments stay untouched
        (
            "{% for i in xs %}{{ i | upper }}{% endfor %}",
            "{% for i in xs %}{{ i | upper }}{% endfor %}",
        ),
    ],
)
def test_rewrites(jinja, jinjo):
    result = convert(jinja, jinja_env=TRIM)
    if jinjo is None:
        assert not result.ok
    else:
        assert result.ok, result.issues
        assert result.text == jinjo


# ---------------------------------------------------------------- unsupported constructs
@pytest.mark.parametrize(
    ("source", "kind"),
    [
        ("{% extends 'base' %}", "extends"),
        ("{% macro m() %}{% endmacro %}", "macro"),
        ("{% import 'm' as m %}", "import"),
        ("{% set ns = namespace(x=1) %}{% set ns.x = 2 %}", "namespace"),
        ("{% for k, v in d.items() %}{% endfor %}", "for-unpack"),
        ("{% for k, v in d.items() %}{% endfor %}", "method-call"),
        ("{% for x in xs if x %}{% endfor %}", "for-if"),
        ("{{ x is defined }}", "test"),
        ("{{ a ~ b }}", "concat"),
        ("{{ a if b }}", "if-without-else"),
        ("{{ range(3) }}", "function"),
        ("{{ x | selectattr('a') }}", "filter"),
        ("{% for x in xs %}{{ loop.cycle('a', 'b') }}{% endfor %}", "loop-attr"),
        ("{% include 'a' ignore missing %}", "include-ignore-missing"),
        ("{% raw %}{{ x }}{% endraw %}", "raw"),
        ("{% set x %}y{% endset %}", "set-block"),
        ("{{ 'a\nb' }}", "jinjo-syntax"),  # Jinja allows newlines in strings, Python syntax not
        ("{% if %}", "jinja-syntax"),
    ],
)
def test_reports_unsupported(source, kind):
    result = convert(source, jinja_env=TRIM)
    assert kind in kinds(result)
    assert not result.ok


def test_issue_has_line_number():
    result = convert("a\nb\n{{ x is defined }}", jinja_env=TRIM)
    assert [(i.line, i.kind) for i in result.issues] == [(3, "test")]


def test_trailing_newline_warning():
    assert "trailing-newline" in kinds(convert("x\n"))
    assert "trailing-newline" not in kinds(convert("x\n", jinja_env=TRIM))


def test_whitespace_warning_without_trim_env():
    assert "whitespace" in kinds(convert("{% if x %}y{% endif %}"))
    assert "whitespace" not in kinds(convert("{% if x %}y{% endif %}", jinja_env=TRIM))
    assert "whitespace" not in kinds(convert("{{ x }}"))  # no statements


# ---------------------------------------------------------------- differential: Jinja == jinjo
TEMPLATES = {
    "main": """\
# {{ title | upper }} ({{ items | length }} items)
{% for item in items %}
  {% if item.n > 1 %}
- {{ loop.index }}/{{ loop.length }} {{ item.name | title }}: {{ item.n * 2 }}\
{{ "!" if loop.last else "" }}
  {% elif item.n == 1 %}
- one: {{ item.name[:3] }}
  {% else %}
- none
  {% endif %}
{% else %}
nothing
{% endfor %}
{% include "footer" %}
""",
    "footer": "-- {{ title | lower | replace(' ', '_') }} {{ [3, 1, 2] | sort | join(',') }}\n",
}
DATA = [
    {
        "title": "My List",
        "items": [{"name": "alpha", "n": 2}, {"name": "beta", "n": 1}, {"name": "c", "n": 0}],
    },
    {"title": "Empty", "items": []},
]


@pytest.mark.parametrize("data", DATA)
def test_differential(data):
    jinja_env = jinja2.Environment(
        loader=jinja2.DictLoader(TEMPLATES),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    expected = jinja_env.get_template("main").render(**data)

    converted = {}
    for name, source in TEMPLATES.items():
        result = convert(source, name, jinja_env=jinja_env)
        assert result.ok, result.issues
        converted[name] = result.text
    actual = Environment(DictLoader(converted)).get_template("main").render(**data)
    assert actual == expected


# ---------------------------------------------------------------- CLI
def test_cli_writes_convertible_templates_and_reports(tmp_path, capsys):
    src = tmp_path / "templates"
    (src / "sub").mkdir(parents=True)
    (src / "ok.j2").write_text("{% include 'x' %}")
    (src / "sub" / "bad.j2").write_text("{% macro m() %}{% endmacro %}")
    (src / "ignored.txt").write_text("{% macro m() %}{% endmacro %}")
    out = tmp_path / "out"

    assert main(["convert", str(src), "--out", str(out), "--trim-blocks"]) == 1
    assert (out / "ok.j2").read_text() == "{% include 'x' ! %}"
    assert not (out / "sub" / "bad.j2").exists()
    report = capsys.readouterr().out
    assert "2 templates, 1 convertible without errors, 1 written" in report
    assert "macro" in report


# ---------------------------------------------------------------- existing Jinja loaders
def test_jinja_loader_adapter_resolves_names_like_jinja():
    """An existing Jinja loader decides what 'master:x' or 'client-3.5.2:x' means;
    jinjo passes names through unchanged, also for nested includes."""
    jinja_loader = jinja2.PrefixLoader(
        {"app": jinja2.DictLoader({"main": "{% include 'app:part' ! %}!", "part": "hi"})},
        delimiter=":",
    )
    env = Environment(JinjaLoader(jinja_loader))
    assert env.get_template("app:main").render() == "hi!"
    with pytest.raises(Exception, match="not found"):
        env.get_template("app:missing")
