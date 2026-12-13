from __future__ import annotations

import os
import shutil
import stat
import threading
from contextlib import suppress
from pathlib import Path

import pytest

from sprout.errors import SproutGenerationError
from sprout.extensions.environment import build_environment
from sprout.renderer import TemplateRenderer, render_templates


def test_render_templates_renders_and_copies(tmp_path: Path) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    (template_dir / "README.md.jinja").write_text("Hello {{ name }}\n", encoding="utf-8")
    (template_dir / "plain.txt").write_text("static\n", encoding="utf-8")

    created = render_templates(
        None,
        template_dir,
        destination,
        {"name": "Sprout"},
    )

    assert (destination / "README.md").read_text(encoding="utf-8") == "Hello Sprout\n"
    assert (destination / "plain.txt").read_text(encoding="utf-8") == "static\n"
    assert Path("README.md") in created
    assert Path("plain.txt") in created


def test_render_templates_translates_destination_write_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    destination.mkdir()
    (template_dir / "README.md.jinja").write_text("Hello\n", encoding="utf-8")
    cause = OSError("platform-specific detail")

    def fail_write_text(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        del self, data, encoding, errors, newline
        raise cause

    monkeypatch.setattr(Path, "write_text", fail_write_text)

    with pytest.raises(SproutGenerationError) as raised:
        render_templates(None, template_dir, destination, {})

    assert str(raised.value) == "failed to write destination file 'README.md'."
    assert raised.value.__cause__ is cause


def test_render_templates_translates_destination_copy_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    destination.mkdir()
    (template_dir / "plain.txt").write_text("static\n", encoding="utf-8")
    cause = OSError("platform-specific detail")

    def fail_copy(
        source: str | Path,
        target: str | Path,
        *,
        follow_symlinks: bool = True,
    ) -> str:
        del source, target, follow_symlinks
        raise cause

    monkeypatch.setattr("sprout.renderer.shutil.copy2", fail_copy)

    with pytest.raises(SproutGenerationError) as raised:
        render_templates(None, template_dir, destination, {})

    assert str(raised.value) == "failed to copy destination file 'plain.txt'."
    assert raised.value.__cause__ is cause


def test_render_templates_supports_rendered_paths_and_skip(tmp_path: Path) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    destination.mkdir()
    (template_dir / "{{ package_name }}.txt.jinja").write_text(
        "{{ package_name }}\n", encoding="utf-8"
    )
    (template_dir / "skip-me.txt").write_text("skip\n", encoding="utf-8")
    (template_dir / "__pycache__").mkdir()
    (template_dir / "__pycache__" / "ignore.pyc").write_text("x", encoding="utf-8")
    (template_dir / "ignore.pyc").write_text("x", encoding="utf-8")

    seen: list[str] = []

    def skip(relative_path: str, _answers: dict[str, object]) -> bool:
        seen.append(relative_path)
        return relative_path == "skip-me.txt"

    created = render_templates(
        None,
        template_dir,
        destination,
        {"package_name": "demo"},
        skip=skip,
        render_paths=True,
        ignore=["*.pyc"],
    )

    assert (destination / "demo.txt").read_text(encoding="utf-8") == "demo\n"
    assert not (destination / "skip-me.txt").exists()
    assert "skip-me.txt" in seen
    assert Path("demo.txt") in created


def test_render_templates_rejects_parent_path_escape(tmp_path: Path) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    destination.mkdir()
    (template_dir / "{{ name }}.txt.jinja").write_text("x\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match="must stay within the destination directory"):
        render_templates(
            None,
            template_dir,
            destination,
            {"name": "../escape"},
            render_paths=True,
        )

    assert not (tmp_path / "escape.txt").exists()


def test_render_templates_rejects_absolute_rendered_path(tmp_path: Path) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    absolute_name = tmp_path / "escape"
    template_dir.mkdir()
    destination.mkdir()
    (template_dir / "{{ name }}.txt.jinja").write_text("x\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match="must stay within the destination directory"):
        render_templates(
            None,
            template_dir,
            destination,
            {"name": str(absolute_name)},
            render_paths=True,
        )

    assert not absolute_name.with_suffix(".txt").exists()


def test_render_templates_preserves_execute_permissions_for_new_jinja_scripts(
    tmp_path: Path,
) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    script = template_dir / "setup.sh.jinja"
    script.write_text("#!/bin/sh\necho {{ name }}\n", encoding="utf-8")
    script.chmod(0o755)
    plain = template_dir / "notes.txt.jinja"
    plain.write_text("hello {{ name }}\n", encoding="utf-8")
    plain.chmod(0o644)

    render_templates(None, template_dir, destination, {"name": "demo"})

    assert os.access(destination / "setup.sh", os.X_OK)
    assert not (stat.S_IMODE((destination / "notes.txt").stat().st_mode) & 0o111)


def test_render_templates_translates_jinja_and_utf8_errors(tmp_path: Path) -> None:
    bad_body_tpl = tmp_path / "bad_body"
    bad_body_tpl.mkdir()
    (bad_body_tpl / "body.txt.jinja").write_text("{% if %}\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match=r"body\.txt\.jinja"):
        render_templates(None, bad_body_tpl, tmp_path / "out1", {})

    bad_path_tpl = tmp_path / "bad_path"
    bad_path_tpl.mkdir()
    (bad_path_tpl / "{{ name | missing_filter }}.txt.jinja").write_text("ok\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match="missing_filter"):
        render_templates(
            None,
            bad_path_tpl,
            tmp_path / "out2",
            {"name": "demo"},
            render_paths=True,
        )

    bad_utf8_tpl = tmp_path / "bad_utf8"
    bad_utf8_tpl.mkdir()
    (bad_utf8_tpl / "bad.txt.jinja").write_bytes(b"\xff\xfe invalid utf-8\n")

    with pytest.raises(SproutGenerationError, match=r"bad\.txt\.jinja.*UTF-8"):
        render_templates(None, bad_utf8_tpl, tmp_path / "out3", {})


def test_render_templates_rejects_symlinked_template_directory(tmp_path: Path) -> None:
    template_dir = tmp_path / "template"
    shared = tmp_path / "shared"
    template_dir.mkdir()
    shared.mkdir()
    (shared / "a.txt").write_text("a\n", encoding="utf-8")
    (template_dir / "linked").symlink_to(shared, target_is_directory=True)

    with pytest.raises(SproutGenerationError, match="symlink"):
        render_templates(None, template_dir, tmp_path / "out", {})


@pytest.mark.parametrize(
    ("filename", "answers"),
    [
        ("{{ slug }}.py.jinja", {"slug": ""}),
        ("{{ slug }}.jinja", {"slug": ""}),
        ("{{ slug }}.py", {"slug": ""}),
        ("{{ slug }}", {"slug": ""}),
        (".{{ slug }}.jinja", {"slug": ""}),
        ("sub/.{{ slug }}.jinja", {"slug": ""}),
        ("{{ slug }}.jinja", {"slug": "."}),
        ("sub/{{ slug }}", {"slug": "."}),
    ],
)
def test_render_templates_rejects_empty_rendered_filename(
    tmp_path: Path,
    filename: str,
    answers: dict[str, str],
) -> None:
    template_dir = tmp_path / "template"
    target = template_dir / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match="must not be empty"):
        render_templates(None, template_dir, tmp_path / "out", answers, render_paths=True)


def test_render_templates_rejects_parent_dot_dot_and_null_byte_rendered_paths(
    tmp_path: Path,
) -> None:
    dot_dot_tpl = tmp_path / "dot_dot"
    dot_dot_tpl.mkdir()
    (dot_dot_tpl / "{{ slug }}.jinja").write_text("x\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match="must stay within the destination directory"):
        render_templates(None, dot_dot_tpl, tmp_path / "out1", {"slug": ".."}, render_paths=True)

    null_tpl = tmp_path / "null_byte"
    null_tpl.mkdir()
    (null_tpl / "{{ slug }}.txt").write_text("x\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match="invalid rendered path"):
        render_templates(None, null_tpl, tmp_path / "out2", {"slug": "a\x00b"}, render_paths=True)


def test_render_templates_allows_literal_dotfiles(tmp_path: Path) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    (template_dir / ".gitignore.jinja").write_text("*.pyc\n", encoding="utf-8")
    (template_dir / ".goreleaser.yml.jinja").write_text("project: {{ name }}\n", encoding="utf-8")

    created = render_templates(None, template_dir, destination, {"name": "demo"}, render_paths=True)

    assert Path(".gitignore") in created
    assert Path(".goreleaser.yml") in created
    assert (destination / ".goreleaser.yml").read_text(encoding="utf-8") == "project: demo\n"


def test_render_templates_rejects_overlong_rendered_filename(tmp_path: Path) -> None:
    template_dir = tmp_path / "template"
    destination = tmp_path / "out"
    template_dir.mkdir()
    destination.mkdir()
    (template_dir / "{{ name }}.txt.jinja").write_text("x\n", encoding="utf-8")

    with pytest.raises(SproutGenerationError, match=r"invalid rendered path"):
        render_templates(
            None,
            template_dir,
            destination,
            {"name": "x" * 300},
            render_paths=True,
        )


def test_concurrent_renders_to_same_destination_do_not_corrupt_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dest = tmp_path / "dest"
    dest.mkdir()
    for name in ("a.txt", "z.txt"):
        (dest / name).write_text(f"orig-{name}\n", encoding="utf-8")

    templates = {tag: tmp_path / tag.lower() for tag in ("A", "B")}
    for tag, tpl in templates.items():
        tpl.mkdir()
        for name in ("a.txt", "z.txt"):
            (tpl / f"{name}.jinja").write_text(f"{tag}-{name}\n", encoding="utf-8")

    real_copy2 = shutil.copy2
    a_in_commit = threading.Event()
    a_calls = 0

    def copy2(src: object, dst: object, **kw: object) -> object:
        nonlocal a_calls
        if threading.current_thread().name == "A":
            a_calls += 1
            if a_calls == 1:
                out = real_copy2(src, dst, **kw)
                a_in_commit.set()
                threading.Event().wait(0.05)
                return out

            raise OSError("injected failure")

        return real_copy2(src, dst, **kw)

    monkeypatch.setattr(shutil, "copy2", copy2)

    def run(tag: str) -> None:
        with suppress(Exception):
            env = build_environment(templates[tag], extensions=())
            renderer = TemplateRenderer(
                env=env,
                template_dir=templates[tag],
                destination=dest,
                answers={},
                render_paths=True,
            )
            renderer.render()

    thread_a = threading.Thread(target=run, args=("A",), name="A")
    thread_a.start()
    assert a_in_commit.wait(5)
    run("B")
    thread_a.join(5)

    assert (dest / "a.txt").read_text(encoding="utf-8") == "B-a.txt\n"
    assert (dest / "z.txt").read_text(encoding="utf-8") == "B-z.txt\n"
