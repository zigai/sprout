from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path

from sprout.errors import SproutScaffoldError

MANIFEST_SOURCE = """from pathlib import Path

from jinja2 import Environment

from sprout import Question


def questions(_env: Environment, destination: Path) -> list[Question]:
    return [
        Question(
            key="project_name",
            prompt="Project name",
            default=destination.name,
        ),
    ]
"""

README_TEMPLATE = "# {{ project_name }}\n"


def _preflight_scaffold(root: Path, files: tuple[tuple[Path, str], ...]) -> None:
    if root.exists() and not root.is_dir():
        if root.is_file():
            raise SproutScaffoldError(f"scaffold destination {root} is a file.")

        raise SproutScaffoldError(f"scaffold destination {root} is not a directory.")

    existing = [path for path, _content in files if path.exists()]
    if existing:
        formatted = ", ".join(str(path) for path in existing)
        raise SproutScaffoldError(f"refusing to overwrite existing scaffold files: {formatted}")

    for parent in (root, root / "template"):
        if parent.exists() and not parent.is_dir():
            raise SproutScaffoldError(f"scaffold path {parent} is not a directory.")

        ancestor = parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent

        if ancestor.exists() and not os.access(ancestor, os.W_OK | os.X_OK):
            raise SproutScaffoldError(f"scaffold directory {ancestor} is not writable.")


def _ensure_parent_dirs(parent: Path, created_dirs: list[Path]) -> None:
    missing_dirs: list[Path] = []
    current = parent
    while not current.exists() and current != current.parent:
        missing_dirs.append(current)
        current = current.parent

    for directory_path in reversed(missing_dirs):
        try:
            directory_path.mkdir(exist_ok=False)
            created_dirs.append(directory_path)
        except FileExistsError:
            if not directory_path.is_dir():
                raise


def _rollback_scaffold(created_files: list[Path], created_dirs: list[Path]) -> None:
    for created_file in reversed(created_files):
        with suppress(OSError):
            created_file.unlink(missing_ok=True)

    for created_dir in reversed(created_dirs):
        with suppress(OSError):
            created_dir.rmdir()


def create_template_scaffold(directory: str | Path = ".") -> tuple[Path, ...]:
    try:
        root = Path(directory).expanduser()
    except RuntimeError as e:
        raise SproutScaffoldError(
            f"cannot determine home directory for scaffold directory '{directory}'."
        ) from e

    try:
        root = root.resolve()
        files = (
            (root / "sprout.py", MANIFEST_SOURCE),
            (root / "template" / "README.md.jinja", README_TEMPLATE),
        )
        _preflight_scaffold(root, files)

        created_files: list[Path] = []
        created_dirs: list[Path] = []
        try:
            for path, content in files:
                _ensure_parent_dirs(path.parent, created_dirs)
                with path.open("x", encoding="utf-8") as file:
                    created_files.append(path)
                    file.write(content)
        except OSError:
            _rollback_scaffold(created_files, created_dirs)
            raise
    except OSError as e:
        raise SproutScaffoldError(f"failed to create template scaffold at {root}.") from e

    return tuple(path for path, _content in files)


__all__ = ["create_template_scaffold"]
