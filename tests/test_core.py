import pytest

from jinjo import (
    ChoiceLoader,
    DictLoader,
    Environment,
    FunctionLoader,
    TemplateError,
    TemplateNotFound,
    tag,
)

BOX = "[{% block head %}H{% endblock %}|{% block body %}B{% endblock %}]"


def render(templates, main="main", **vars):
    return Environment(DictLoader(templates)).get_template(main).render(**vars)


def render_error(templates, **vars) -> str:
    with pytest.raises(TemplateError) as exc:
        render(templates, **vars)
    return str(exc.value)


# ---------------------------------------------------------------- set targets
@pytest.mark.parametrize(
    ("src", "expected"),
    [
        ("{% for i in [1] %}{% set x = 1 %}{% endfor %}{{ x | default('gone') }}", "gone"),
        ("{% for i in [1,2] %}{% set x = i -> parent %}{% endfor %}{{ x }}", "2"),
        # parent = exactly one level: from the inner loop only up to the outer loop's iteration
        (
            "{% for a in [1] %}{% for b in [5] %}{% set x = b -> parent %}{% endfor %}"
            "{{ x }}{% endfor %}{{ x | default('-') }}",
            "5-",
        ),
        (
            "{% for a in [1] %}{% for b in [5] %}{% set x = b -> export %}{% endfor %}"
            "{% endfor %}{{ x }}",
            "5",
        ),
        ("{% if 1 %}{% set x = 'if has no scope' %}{% endif %}{{ x }}", "if has no scope"),
    ],
)
def test_set_targets(src, expected):
    assert render({"main": src}) == expected


def test_set_parent_from_include_reaches_sibling():
    templates = {
        "main": "{% include 'a' ! %}{% include 'b' ! %}",
        "a": "{% set x = 7 -> parent %}",
        "b": "{{ x }}",
    }
    assert render(templates) == "7"


def test_include_sees_loop():
    templates = {
        "main": "{% for i in 'ab' %}{% include 'inc' ! %}{% endfor %}",
        "inc": "{{ i }}{{ loop.index }}",
    }
    assert render(templates) == "a1b2"


def test_loop_parent():
    src = "{% for a in [1,2] %}{% for b in [1] %}{{ loop.parent.index }}{% endfor %}{% endfor %}"
    assert render({"main": src}) == "12"


# ---------------------------------------------------------------- include + blocks
@pytest.mark.parametrize(
    ("src", "expected"),
    [
        ("{% include 'box' ! %}", "[H|B]"),
        ("{% include 'box' %}{% endinclude %}", "[H|B]"),
        ("{% include 'box' %}{% block body %}b{% endblock %}{% endinclude %}", "[H|b]"),
        (
            "{% for i in [1,2] %}{% include 'box' %}{% block head %}{{ i }}{% endblock %}"
            "{% endinclude %}{% endfor %}",
            "[1|B][2|B]",
        ),
        (
            "{% include 'box' %}{% block body %}{% include 'box' %}{% block head %}in"
            "{% endblock %}{% endinclude %}{% endblock %}{% endinclude %}",
            "[H|[in|B]]",
        ),
        # an include inside an override is not affected by the outer overrides
        (
            "{% include 'box' %}{% block head %}{% include 'box' ! %}{% endblock %}"
            "{% endinclude %}",
            "[[H|B]|B]",
        ),
    ],
)
def test_include(src, expected):
    assert render({"main": src, "box": BOX}) == expected


def test_self_closing_block_is_overridable():
    layout = "a{% block extra ! %}b"
    assert render({"main": "{% include 'l' ! %}", "l": layout}) == "ab"
    src = "{% include 'l' %}{% block extra %}X{% endblock %}{% endinclude %}"
    assert render({"main": src, "l": layout}) == "aXb"


# ---------------------------------------------------------------- loaders
def test_choice_loader_as_variant_chain():
    default = DictLoader({"main": "{% include 'f' ! %}", "f": "default"}, prefix="default:")
    prod = DictLoader({"f": "prod"}, prefix="prod:")
    assert Environment(default).get_template("main").render() == "default"
    assert Environment(ChoiceLoader(prod, default)).get_template("main").render() == "prod"


def test_function_loader_is_called_once_per_name_and_render():
    calls = []

    def fetch(name):
        calls.append(name)
        return {"main": "{% for i in [1,2,3] %}{% include 'row' ! %}{% endfor %}", "row": "r"}.get(
            name
        )

    env = Environment(FunctionLoader(fetch))
    assert env.get_template("main").render() == "rrr"
    assert calls == ["main", "row"]


def test_default_loader_is_the_filesystem(tmp_path, monkeypatch):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "a.j2").write_text("{% include 'b.j2' ! %}a")
    (tmp_path / "templates" / "b.j2").write_text("b")
    (tmp_path / "root.j2").write_text("{% include 'templates/b.j2' ! %}!")
    monkeypatch.chdir(tmp_path)
    # names are relative to the loader's root (as in Jinja), not to the including template
    assert Environment().get_template("root.j2").render() == "b!"
    assert Environment("templates").get_template("a.j2").render() == "ba"
    with pytest.raises(TemplateNotFound):
        Environment("templates").get_template("../outside.j2")


def test_chain_of_responsibility():
    """Each loader decides: not mine (None) or mine but missing (TemplateNotFound: stop)."""

    def client_templates(name):
        if not name.startswith("client-3.5.2:"):
            return None  # not responsible
        templates = {"client-3.5.2:footer": "client footer"}
        if name not in templates:
            raise TemplateNotFound(name, "not in client 3.5.2")  # responsible, but missing
        return templates[name]

    master = DictLoader({"footer": "master footer", "client-3.5.2:header": "WRONG"})
    env = Environment(ChoiceLoader(FunctionLoader(client_templates), master))
    assert env.get_template("client-3.5.2:footer").render() == "client footer"
    assert env.get_template("footer").render() == "master footer"
    with pytest.raises(TemplateNotFound, match=r"not in client 3\.5\.2"):
        env.get_template("client-3.5.2:header")  # must not fall through to master


def test_template_not_found():
    with pytest.raises(TemplateError, match="template 'nope' not found"):
        Environment(DictLoader({})).get_template("nope")


def test_jinja_literals():
    assert render({"main": "{{ true }}{{ false }}{{ none | default('-') }}"}) == "TrueFalse-"


# ---------------------------------------------------------------- extensions
def test_custom_tag():
    @tag("shout", body=True)
    def shout(node, ctx):
        return ctx.render(node.body).upper() + "!"

    from jinjo import BUILTIN_TAGS

    env = Environment(
        DictLoader({"main": "{% shout %}hi {{ x }}{% endshout %}"}),
        tags=[*BUILTIN_TAGS, shout],
    )
    assert env.get_template("main").render(x="you") == "HI YOU!"


# ---------------------------------------------------------------- whitespace
def test_statement_lines_leave_no_blank_lines():
    src = "a\n{% for i in [1,2] %}\n  {{ i }}\n{% endfor %}\nb\n"
    assert render({"main": src}) == "a\n  1\n  2\nb\n"


# ---------------------------------------------------------------- errors
@pytest.mark.parametrize(
    ("templates", "message"),
    [
        ({"main": "{% include 'box' %}"}, "main:1: 'include' opened here is never closed"),
        ({"main": "{% include 'box' %}x{% endinclude %}", "box": BOX}, "only {% block %} tags"),
        ({"main": "{% set x = 1 -> global %}"}, "unknown target 'global'"),
        ({"main": "{% set x = 1 ! %}"}, "'set' has no body, '!' is not allowed"),
        (
            {"main": "a\n{% for i in x %}\n{% endif %}"},
            "main:3: unknown tag 'endif' (expected else or endfor)",
        ),
        ({"main": "\n\n{{ nope }}"}, "main:3: 'nope' is undefined"),
        ({"main": "{{ x.__class__ }}"}, "private attribute"),
        ({"main": "{% include 'inc' ! %}", "inc": "1\n{{ 1 / 0 }}"}, "inc:2: ZeroDivisionError"),
    ],
)
def test_errors(templates, message):
    assert message in render_error(templates, x=1)
