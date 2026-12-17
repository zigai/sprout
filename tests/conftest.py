from __future__ import annotations

import os
import textwrap
from collections.abc import Mapping
from pathlib import Path

import pytest

from tests.support.template_factory import TemplateFactory


@pytest.fixture(autouse=True)
def isolate_registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config_dir = tmp_path / "config"

    def fake_user_config_path(*args: object, **kwargs: object) -> Path:
        return config_dir

    monkeypatch.setattr("sprout.registry.user_config_path", fake_user_config_path)


@pytest.fixture
def unknown_home_user(monkeypatch: pytest.MonkeyPatch) -> str:
    # Windows guesses a sibling profile directory for any ~user, so simulate a failed lookup.
    user = "nosuchuser999"
    original_expanduser = os.path.expanduser

    def expanduser(path: str) -> str:
        if path.startswith(f"~{user}"):
            return path

        return original_expanduser(path)

    monkeypatch.setattr(os.path, "expanduser", expanduser)
    return user


@pytest.fixture
def make_template(tmp_path: Path) -> TemplateFactory:
    counter = 0

    def _make(
        manifest_source: str,
        files: Mapping[str, str] | None = None,
    ) -> Path:
        nonlocal counter
        counter += 1

        root = tmp_path / f"template_{counter}"
        root.mkdir()
        (root / "sprout.py").write_text(
            textwrap.dedent(manifest_source).lstrip(),
            encoding="utf-8",
        )

        template_files = (
            dict(files)
            if files is not None
            else {"template/README.md.jinja": "name={{ name|default('demo') }}\n"}
        )
        for relative, content in template_files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")

        return root

    return _make
