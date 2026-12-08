"""Load and render versioned system prompts.

The prompt is a template with `$placeholders` (string.Template, not str.format,
so the prose can contain braces safely). `render` fails loudly if a placeholder
is left unfilled: a prompt that says "Today is $today" to the model is a bug
that would otherwise only show up as a wrong booking date.
"""

from __future__ import annotations

from pathlib import Path
from string import Template

PROMPTS_DIR = Path(__file__).parent

# Bump when the receptionist prompt changes behaviour; it is logged with every
# call so a change in eval scores can be traced to a prompt version.
RECEPTIONIST_VERSION = "receptionist.v1"


def load(name: str = RECEPTIONIST_VERSION) -> Template:
    return Template((PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8"))


def render(values: dict[str, str], name: str = RECEPTIONIST_VERSION) -> str:
    """Fill every placeholder. Raises KeyError naming the first missing one."""
    return load(name).substitute(values)
