from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv


def _tool_root() -> Path:
    # research_wiki/env.py → package dir → checkout root for an editable install
    return Path(__file__).resolve().parent.parent


def load_env(vault: Path | None = None, *, tool_root: Path | None = None) -> None:
    """Load `.env` files without overriding variables already in the environment.

    Precedence (highest first): existing environment, vault `.env`, cwd `.env`,
    the tool checkout's `.env`.
    """
    seen: set[Path] = set()
    paths: list[Path] = []

    def add(path: Path) -> None:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            paths.append(path)

    if vault is not None:
        add(vault / ".env")
    add(Path.cwd() / ".env")
    add((tool_root or _tool_root()) / ".env")
    for path in paths:
        if path.is_file():
            load_dotenv(path, override=False)
