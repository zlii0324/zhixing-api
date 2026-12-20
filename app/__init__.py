"""Read the backend's own .env before settings, CLI jobs or Alembic import the application."""
from collections.abc import MutableMapping
import os
from pathlib import Path

from dotenv import dotenv_values


def load_environment(path: Path, env: MutableMapping[str, str] = os.environ) -> None:
    # A password can literally contain ${...}. Do not expand or execute file contents.
    values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    external_url = bool(env.get("DATABASE_URL"))
    external_parts = any(k.startswith("DB__") for k in env)
    for name, value in values.items():
        if value is None:
            continue
        if (external_url and name.startswith("DB__")) or (external_parts and name == "DATABASE_URL"):
            continue
        env.setdefault(name, value)


if os.getenv("PYTHON_DOTENV_DISABLED") != "1":
    load_environment(Path(__file__).resolve().parents[1] / ".env")
