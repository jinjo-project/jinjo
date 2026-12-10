"""jinjo: a Jinja-like template engine with composable includes, explicit scopes
and an extension API that the built-in tags use themselves."""

from .engine import (
    UNDEFINED,
    Args,
    ChoiceLoader,
    Context,
    DictLoader,
    Environment,
    FileSystemLoader,
    FunctionLoader,
    JinjaLoader,
    Loader,
    Scope,
    Section,
    Source,
    Tag,
    TagSpec,
    Template,
    TemplateError,
    TemplateNotFound,
    TemplateSyntaxError,
    UndefinedError,
    tag,
)
from .std_tags import BUILTIN_FILTERS, BUILTIN_TAGS

__version__ = "0.0.1"

__all__ = [
    "BUILTIN_FILTERS",
    "BUILTIN_TAGS",
    "UNDEFINED",
    "Args",
    "ChoiceLoader",
    "Context",
    "DictLoader",
    "Environment",
    "FileSystemLoader",
    "FunctionLoader",
    "JinjaLoader",
    "Loader",
    "Scope",
    "Section",
    "Source",
    "Tag",
    "TagSpec",
    "Template",
    "TemplateError",
    "TemplateNotFound",
    "TemplateSyntaxError",
    "UndefinedError",
    "tag",
]
