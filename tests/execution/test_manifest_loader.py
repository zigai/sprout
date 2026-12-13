from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType

import pytest
from jinja2 import Environment
from jinja2.ext import Extension

from sprout.errors import SproutManifestError
from sprout.manifest import Manifest
from sprout.manifest_loader import (
    ManifestReader,
    load_manifest,
    load_manifest_module,
    resolve_questions,
)
from sprout.prompt.question import Question
from sprout.prompt.style import RailStyle
from tests.support.template_factory import TemplateFactory


class DummyExtension(Extension):
    pass


def test_manifest_questions_is_required() -> None:
    module = ModuleType("manifest_module")

    with pytest.raises(SproutManifestError, match="must define a questions variable"):
        ManifestReader(vars(module)).questions()


def test_manifest_questions_rejects_invalid_types() -> None:
    module = ModuleType("manifest_module")

    module.questions = 123

    with pytest.raises(SproutManifestError, match="must be a sequence or a callable"):
        ManifestReader(vars(module)).questions()

    module.questions = "not-a-sequence-of-questions"

    with pytest.raises(SproutManifestError, match="must be a sequence or a callable"):
        ManifestReader(vars(module)).questions()


def test_manifest_questions_callable_signature_validation() -> None:
    module = ModuleType("manifest_module")

    def questions() -> list[Question]:
        return []

    module.questions = questions

    with pytest.raises(SproutManifestError, match="must accept exactly two positional"):
        ManifestReader(vars(module)).questions()

    def valid_questions(_env: Environment, _destination: Path) -> list[Question]:
        return [Question(key="name", prompt="Name")]

    module.questions = valid_questions
    resolved = ManifestReader(vars(module)).questions()
    assert callable(resolved)


def test_callable_questions_source_is_accepted() -> None:
    env = Environment()
    destination = Path()

    questions = [Question(key="name", prompt="Name")]
    resolved = list(
        Manifest(questions=lambda _env, _destination: questions).questions(env, destination)
    )

    assert len(resolved) == 1
    assert resolved[0].key == "name"


def test_manifest_apply_must_be_callable() -> None:
    module = ModuleType("manifest_module")
    module.apply = "nope"

    with pytest.raises(SproutManifestError, match=r"apply in sprout\.py must be a callable"):
        ManifestReader(vars(module)).apply()


def test_manifest_style_must_be_style_instance() -> None:
    module = ModuleType("manifest_module")
    module.style = "nope"

    with pytest.raises(
        SproutManifestError,
        match=r"must be an instance of sprout\.CompactStyle or sprout\.RailStyle",
    ):
        ManifestReader(vars(module)).style()


def test_manifest_extensions_validation() -> None:
    module = ModuleType("manifest_module")
    module.extensions = 5

    with pytest.raises(SproutManifestError, match="must be a sequence of Jinja2 extensions"):
        ManifestReader(vars(module)).extensions()

    module.extensions = "nope"

    with pytest.raises(SproutManifestError, match="must be a sequence of Jinja2 extensions"):
        ManifestReader(vars(module)).extensions()

    module.extensions = [object]

    with pytest.raises(SproutManifestError, match="must be a Jinja2 Extension subclass"):
        ManifestReader(vars(module)).extensions()

    module.extensions = [DummyExtension]
    assert ManifestReader(vars(module)).extensions() == (DummyExtension,)


def test_manifest_skip_accepts_two_positional_args() -> None:
    module = ModuleType("test_manifest")

    def should_skip_file(relative_path: str, answers: dict[str, object]) -> bool:
        return False

    module.should_skip_file = should_skip_file

    skip = ManifestReader(vars(module)).skip()

    assert skip is not None
    assert skip("README.md", {}) is False


def test_manifest_skip_rejects_non_callable() -> None:
    module = ModuleType("test_manifest")
    module.should_skip_file = "not-a-function"

    with pytest.raises(SproutManifestError, match="must be a callable"):
        ManifestReader(vars(module)).skip()


def test_manifest_skip_rejects_wrong_arity() -> None:
    module = ModuleType("test_manifest")

    def should_skip_file(relative_path: str) -> bool:
        return False

    module.should_skip_file = should_skip_file

    with pytest.raises(SproutManifestError, match="must accept exactly two positional parameters"):
        ManifestReader(vars(module)).skip()


def test_manifest_skip_rejects_keyword_only_signature() -> None:
    module = ModuleType("test_manifest")

    def should_skip_file(*, relative_path: str, answers: dict[str, object]) -> bool:
        return False

    module.should_skip_file = should_skip_file

    with pytest.raises(SproutManifestError, match="must accept exactly two positional parameters"):
        ManifestReader(vars(module)).skip()


def test_manifest_skip_rejects_non_bool_result() -> None:
    module = ModuleType("test_manifest")

    def should_skip_file(relative_path: str, answers: dict[str, object]) -> str:
        return "no"

    module.should_skip_file = should_skip_file
    skip = ManifestReader(vars(module)).skip()

    assert skip is not None

    with pytest.raises(SproutManifestError, match="must return a bool"):
        skip("README.md", {})


def test_manifest_title_validation() -> None:
    module = ModuleType("manifest_module")
    module.title = 123

    with pytest.raises(SproutManifestError, match="must be a string or a callable"):
        ManifestReader(vars(module)).title()


def test_manifest_template_dir_validation() -> None:
    module = ModuleType("manifest_module")
    module.template_dir = 123

    with pytest.raises(SproutManifestError, match="must be a string or a Path"):
        ManifestReader(vars(module)).template_dir()


def test_manifest_cli_boolean_style_defaults_to_flags() -> None:
    module = ModuleType("manifest_module")

    assert ManifestReader(vars(module)).cli_boolean_style() == "flags"


def test_manifest_cli_boolean_style_validation() -> None:
    module = ModuleType("manifest_module")
    module.cli_boolean_style = "yes-no"
    assert ManifestReader(vars(module)).cli_boolean_style() == "yes-no"

    module.cli_boolean_style = "both"

    with pytest.raises(SproutManifestError, match="must be 'flags' or 'yes-no'"):
        ManifestReader(vars(module)).cli_boolean_style()


def test_resolve_questions_validates_shape() -> None:
    env = Environment()
    destination = Path()

    with pytest.raises(SproutManifestError, match="questions must be a sequence"):
        resolve_questions(lambda _env, _dest: 123, env, destination)

    with pytest.raises(SproutManifestError, match="must be a Question instance"):
        resolve_questions([object()], env, destination)

    resolved = resolve_questions(
        [Question(key="name", prompt="Name")],
        env,
        destination,
    )
    assert [question.key for question in resolved] == ["name"]


def test_load_manifest_requires_sprout_file(tmp_path: Path) -> None:
    with pytest.raises(SproutManifestError, match=r"is missing sprout\.py"):
        load_manifest(tmp_path)


def test_load_manifest_module_supports_local_imports(tmp_path: Path) -> None:
    root = tmp_path / "template"
    root.mkdir()
    (root / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")
    manifest_path = root / "sprout.py"
    manifest_path.write_text(
        "from helper import VALUE\nquestions = []\nloaded_value = VALUE\n",
        encoding="utf-8",
    )

    module = load_manifest_module(root, manifest_path)

    assert module.loaded_value == 42
    assert "sprout_template_manifest" not in sys.modules
    assert str(root) not in sys.path


def test_load_manifest_happy_path(make_template: TemplateFactory) -> None:
    template_root = make_template(
        """
        from sprout import Question, RailStyle

        questions = [Question(key="name", prompt="Name")]
        style = RailStyle()
        template_dir = "template"
        cli_boolean_style = "yes-no"

        def should_skip_file(relative_path, answers):
            return False
        """
    )

    manifest = load_manifest(template_root)

    assert manifest.style is not None
    assert isinstance(manifest.style, RailStyle)
    assert manifest.template_dir == "template"
    assert manifest.cli_boolean_style == "yes-no"
    assert manifest.skip is not None
    assert not manifest.skip("README.md.jinja", {})


def test_load_manifest_rejects_invalid_apply(make_template: TemplateFactory) -> None:
    template_root = make_template(
        """
        from sprout import Question

        questions = [Question(key="name", prompt="Name")]
        apply = 5
        """
    )

    with pytest.raises(SproutManifestError, match=r"apply in sprout\.py must be a callable"):
        load_manifest(template_root)


def test_load_manifest_translates_syntax_and_import_errors(tmp_path: Path) -> None:
    syntax_root = tmp_path / "syntax"
    syntax_root.mkdir()
    (syntax_root / "sprout.py").write_text("questions = [\n", encoding="utf-8")

    with pytest.raises(SproutManifestError, match=r"sprout\.py"):
        load_manifest(syntax_root)

    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    (runtime_root / "sprout.py").write_text(
        "from nonexistent_local_mod import VALUE\nquestions = []\n",
        encoding="utf-8",
    )

    with pytest.raises(SproutManifestError, match=r"sprout\.py"):
        load_manifest(runtime_root)


def test_resolve_questions_translates_callable_errors(tmp_path: Path) -> None:
    module = ModuleType("manifest_module")

    def broken_questions(_env: Environment, _destination: Path) -> list[Question]:
        raise RuntimeError("broken questions")

    module.questions = broken_questions
    source = ManifestReader(vars(module)).questions()

    with pytest.raises(SproutManifestError, match="failed to resolve questions"):
        resolve_questions(source, Environment(), tmp_path)
