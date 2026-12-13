from __future__ import annotations

import json
from pathlib import Path

import pytest

from sprout.cli.app import main
from sprout.validate import validate_template


def _write_template(
    root: Path,
    manifest_source: str,
    files: dict[str, str | bytes],
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "sprout.py").write_text(manifest_source, encoding="utf-8")
    template_dir = root / "template"
    template_dir.mkdir(exist_ok=True)
    for relative, content in files.items():
        target = template_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")

    return root


def test_validate_template_passes_for_valid_template_with_choices_and_workflows(
    tmp_path: Path,
) -> None:
    root = _write_template(
        tmp_path / "good",
        """
from sprout import Question, git_questions, render_project, skip_workflows, workflow_question

def questions(env, destination):
    return [
        Question(key="project_name", prompt="Project name", default=destination.name),
        Question(
            key="kind",
            prompt="Kind",
            choices=[("lib", "Library"), ("app", "App")],
            default="lib",
        ),
        Question.yes_no(key="include_docs", prompt="Include docs?", default=False),
        workflow_question([("ci", "CI")], default=[]),
        *git_questions(),
    ]

def should_skip_file(relative_path, answers):
    if relative_path == "main.txt.jinja" and answers.get("kind") != "app":
        return True
    if relative_path == "docs.md.jinja" and not answers.get("include_docs"):
        return True
    return skip_workflows(relative_path, answers, {".github/workflows/ci.yml.jinja": "ci"})

def apply(context):
    return render_project(context, skip=should_skip_file)
""".strip()
        + "\n",
        {
            "README.md.jinja": "# {{ project_name }}\n",
            "Justfile.jinja": "name := '{{ project_name }}'\ncheck:\n    echo {{ '{{' }} name {{ '}}' }}\n",
            "config.json.jinja": '{"name": "{{ project_name }}"}\n',
            "settings.toml.jinja": 'name = "{{ project_name }}"\n',
            "main.txt.jinja": "App entry for {{ project_name }}\n",
            "docs.md.jinja": "# Docs for {{ project_name }}\n",
            ".github/workflows/ci.yml.jinja": (
                "name: CI\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
                "    steps:\n      - run: echo {% raw %}${{ github.ref }}{% endraw %}\n"
            ),
            "static/theme.html": "<p>{{ external_theme_variable }}</p>\n",
            "assets/sample.bin": b"\x00\x01\x02\x03",
        },
    )

    result = validate_template(root)

    assert result.ok
    assert result.issues == ()
    assert result.template_files == 9
    assert result.covered_files == 9
    assert result.scenarios_run >= 3


def test_validate_template_reports_missing_manifest(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    result = validate_template(empty)

    assert not result.ok
    assert any(issue.code == "manifest" for issue in result.issues)


def test_validate_template_catches_jinja_syntax_error_in_skipped_file(tmp_path: Path) -> None:
    root = _write_template(
        tmp_path / "bad-jinja",
        """
from sprout import Question

questions = [Question(key="project_name", prompt="Name", default="demo")]

def should_skip_file(relative_path, answers):
    return relative_path == "broken.txt.jinja"
""".strip()
        + "\n",
        {
            "README.md.jinja": "# {{ project_name }}\n",
            "broken.txt.jinja": "{% if project_name %}missing endif\n",
        },
    )

    result = validate_template(root, strict_coverage=False)

    assert not result.ok
    assert any(
        issue.code == "jinja_syntax" and issue.path == "broken.txt.jinja" for issue in result.issues
    )


def test_validate_template_catches_undefined_variable_during_render(tmp_path: Path) -> None:
    root = _write_template(
        tmp_path / "undefined-var",
        """
from sprout import Question

questions = [Question(key="project_name", prompt="Name", default="demo")]
""".strip()
        + "\n",
        {"README.md.jinja": "# {{ nonexistent_var }}\n"},
    )

    result = validate_template(root)

    assert not result.ok
    assert any(issue.code == "render" for issue in result.issues)


def test_validate_template_catches_invalid_default_and_duplicate_keys(tmp_path: Path) -> None:
    root = _write_template(
        tmp_path / "bad-questions",
        """
from sprout import Question

def must_be_alpha(value):
    return (value.isalpha(), "must be letters only")

questions = [
    Question(key="name", prompt="Name", default="123", validators=[must_be_alpha]),
    Question(key="name", prompt="Duplicate", default="abc"),
]
""".strip()
        + "\n",
        {"README.md.jinja": "# {{ name }}\n"},
    )

    result = validate_template(root)

    assert not result.ok
    question_messages = [issue.message for issue in result.issues if issue.code == "question"]
    assert any("Duplicate question key" in msg for msg in question_messages)
    assert any("must be letters only" in msg for msg in question_messages)


def test_validate_template_catches_unrendered_markers_and_forgotten_jinja_suffix(
    tmp_path: Path,
) -> None:
    root = _write_template(
        tmp_path / "markers",
        """
from sprout import Question

questions = [Question(key="project_name", prompt="Name", default="demo")]
""".strip()
        + "\n",
        {
            "leaked.txt.jinja": "{% raw %}{{ leftover }}{% endraw %}\n",
            "forgotten.txt": "Hello {{ project_name }}\n",
        },
    )

    result = validate_template(root)

    assert not result.ok
    marker_paths = {issue.path for issue in result.issues if issue.code == "unrendered_marker"}
    assert marker_paths == {"leaked.txt", "forgotten.txt"}


def test_validate_template_catches_invalid_json_toml_and_yaml(tmp_path: Path) -> None:
    root = _write_template(
        tmp_path / "bad-config",
        """
from sprout import Question

questions = [Question(key="project_name", prompt="Name", default="demo")]
""".strip()
        + "\n",
        {
            "broken.json.jinja": '{"name": "{{ project_name }}",}\n',
            "broken.toml.jinja": "name = [unterminated\n",
            "broken.yml.jinja": "key: [unclosed\n",
        },
    )

    result = validate_template(root)

    assert not result.ok
    config_paths = {issue.path for issue in result.issues if issue.code == "config_syntax"}
    assert config_paths == {"broken.json", "broken.toml", "broken.yml"}


def test_validate_template_reports_uncovered_files_only_when_strict(tmp_path: Path) -> None:
    root = _write_template(
        tmp_path / "uncovered",
        """
from sprout import Question

questions = [Question(key="project_name", prompt="Name", default="demo")]

def should_skip_file(relative_path, answers):
    return relative_path == "dead.txt.jinja"
""".strip()
        + "\n",
        {
            "README.md.jinja": "# {{ project_name }}\n",
            "dead.txt.jinja": "never rendered\n",
        },
    )

    strict_result = validate_template(root, strict_coverage=True)
    relaxed_result = validate_template(root, strict_coverage=False)

    assert not strict_result.ok
    assert any(
        issue.code == "coverage" and issue.path == "dead.txt.jinja"
        for issue in strict_result.issues
    )
    assert relaxed_result.ok


def test_validate_template_forces_safety_off_for_git_and_github_post_actions(
    tmp_path: Path,
) -> None:
    root = _write_template(
        tmp_path / "safe-git",
        """
from sprout import Question, git_questions

def questions(env, destination):
    return [
        Question(key="project_name", prompt="Name", default="demo"),
        *git_questions(default_create_github_repo=True, require_github_url=False),
    ]

def apply(context):
    assert context.answers["create_github_repo"] is False
    assert context.answers["git_init"] is False
    from sprout import render_templates
    return render_templates(
        context.env,
        context.template_dir,
        context.destination,
        context.answers,
        render_paths=True,
    )
""".strip()
        + "\n",
        {"README.md.jinja": "# {{ project_name }}\n"},
    )

    result = validate_template(root)

    assert result.ok


def test_cli_validate_command_exit_codes_and_json_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    good = _write_template(
        tmp_path / "cli-good",
        """
from sprout import Question

questions = [Question(key="project_name", prompt="Name", default="demo")]
""".strip()
        + "\n",
        {"README.md.jinja": "# {{ project_name }}\n"},
    )
    bad = _write_template(
        tmp_path / "cli-bad",
        """
from sprout import Question

questions = [Question(key="project_name", prompt="Name", default="demo")]

def should_skip_file(relative_path, answers):
    return relative_path == "dead.txt.jinja"
""".strip()
        + "\n",
        {
            "README.md.jinja": "# {{ project_name }}\n",
            "dead.txt.jinja": "unused\n",
        },
    )

    monkeypatch.chdir(good)
    assert main(["validate", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["covered_files"] == 1
    assert payload["template_files"] == 1

    assert main(["validate", str(bad), "--json"]) == 1
    bad_payload = json.loads(capsys.readouterr().out)
    assert bad_payload["ok"] is False
    assert any(issue["code"] == "coverage" for issue in bad_payload["issues"])

    assert main(["validate", str(bad), "--no-strict-coverage"]) == 0
    assert "Validated" in capsys.readouterr().out


def test_validate_template_accepts_yaml_streams_and_rejects_broken_later_documents(
    tmp_path: Path,
) -> None:
    good = _write_template(
        tmp_path / "good-stream",
        "questions = []\n",
        {"stream.yaml": "a: 1\n---\nb: 2\n"},
    )
    bad = _write_template(
        tmp_path / "bad-stream",
        "questions = []\n",
        {"stream.yaml": "a: 1\n---\nkey: [unclosed\n"},
    )

    good_result = validate_template(good)
    bad_result = validate_template(bad)

    assert good_result.ok
    assert any(
        issue.code == "config_syntax" and issue.path == "stream.yaml" for issue in bad_result.issues
    )


def test_validate_template_allows_github_expressions_outside_rendered_workflows(
    tmp_path: Path,
) -> None:
    root = _write_template(
        tmp_path / "gh-expr",
        """
from sprout import Question

questions = [Question(key="name", prompt="Name", default="demo")]
""".strip()
        + "\n",
        {
            ".github/workflows/ci.yml": "on: workflow_dispatch\nrun: echo ${{ github.event.inputs.name }}\n",
            "action.yml.jinja": "run: echo {% raw %}${{ inputs.name }}{% endraw %}\n",
            "docs/usage.md.jinja": "```yaml\nrun: echo {% raw %}${{ inputs.name }}{% endraw %}\n```\n",
        },
    )

    result = validate_template(root)

    assert result.ok
    assert result.issues == ()


def test_validate_template_tracks_direct_env_renders_only_when_rendered(
    tmp_path: Path,
) -> None:
    root = _write_template(
        tmp_path / "direct-render",
        """
questions = []

def apply(context):
    rendered = context.env.get_template("README.md.jinja")
    _loaded_only = context.env.get_template("unused.txt.jinja")
    out = context.destination / "README.md"
    out.write_text(rendered.render(**context.answers), encoding="utf-8")
    return [out]
""".strip()
        + "\n",
        {
            "README.md.jinja": "# Demo\n",
            "unused.txt.jinja": "never rendered\n",
        },
    )

    result = validate_template(root, strict_coverage=True)

    assert result.covered_files == 1
    assert result.template_files == 2
    assert [(issue.code, issue.path) for issue in result.issues] == [
        ("coverage", "unused.txt.jinja")
    ]


def test_validate_template_reports_deep_and_huge_config_as_config_syntax(
    tmp_path: Path,
) -> None:
    root = _write_template(
        tmp_path / "deep-config",
        """
from sprout import Question

questions = [Question(key="name", prompt="Name", default="demo")]
""".strip()
        + "\n",
        {
            "deep.json.jinja": "[" * 20000 + "]" * 20000 + "\n",
            "huge.json.jinja": '{"n": ' + "9" * 6000 + "}\n",
            "deep.toml.jinja": "a = " + "[" * 20000 + "]" * 20000 + "\n",
            "deep.yaml.jinja": "[" * 2000 + "]" * 2000 + "\n",
            "bad.toml.jinja": "name = [unterminated\n",
        },
    )

    result = validate_template(root)

    assert result.scenarios_run >= 1
    config_paths = {issue.path for issue in result.issues if issue.code == "config_syntax"}
    assert {"huge.json", "deep.toml", "deep.yaml", "bad.toml"}.issubset(config_paths)
    assert all(issue.code == "config_syntax" for issue in result.issues)
