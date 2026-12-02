"""Load agent instructions from validated YAML prompt files."""

from __future__ import annotations

from pathlib import Path

import yaml


PROMPT_DIR = Path(__file__).resolve().parents[1] / "configs" / "prompts"


def load_prompt_text(path: Path, field: str) -> str:
    """Read one nonempty text field from a YAML prompt file."""

    with path.open(encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    if not isinstance(document, dict) or set(document) != {field}:
        raise ValueError(f"{path} must contain only a {field} prompt.")
    value = document[field]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path} must contain a nonempty {field} prompt.")
    return value


def load_system_prompt(name: str, *, directory: Path = PROMPT_DIR) -> str:
    """Return the exact system message stored under the YAML ``system`` key."""

    if not name.isidentifier():
        raise ValueError("Prompt name must be a simple identifier.")
    return load_prompt_text(directory / f"{name}.yaml", "system")
