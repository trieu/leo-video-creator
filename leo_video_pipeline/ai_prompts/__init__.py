"""Packaged prompt templates used by the AI workflows."""
from functools import cache
from importlib import resources
from string import Template


@cache
def _template(name: str) -> Template:
    path = resources.files(__package__).joinpath(name)
    return Template(path.read_text(encoding="utf-8").rstrip("\n"))


def render_prompt(name: str, **context: object) -> str:
    """Render a packaged prompt template with the supplied dynamic context."""
    return _template(name).substitute(context)
