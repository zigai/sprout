from __future__ import annotations

import json
import re
import tempfile
import tomllib
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import yaml
from jinja2 import Environment, StrictUndefined, Template, TemplateError

from sprout.errors import SproutError
from sprout.execution import resolve_template_directory, resolve_title
from sprout.extensions.environment import build_environment
from sprout.helpers.github import is_github_repository_url
from sprout.manifest import Manifest, ManifestContext
from sprout.manifest_loader import load_manifest, resolve_questions
from sprout.prompt.processing import AnswerProcessor
from sprout.prompt.question import YES_NO_CHOICES, DefaultValue, Question, parse_yes_no
from sprout.prompt.style import CompactStyle
from sprout.questions import question_cli_destinations
from sprout.renderer import list_template_files, render_templates, track_rendered_sources
from sprout.template_source import TemplateSource

_UNRENDERED_COMMENT_PATTERN = re.compile(r"(?<!\$)\{#")
_UNRENDERED_EXPR_PATTERN = re.compile(r"(?<!\$)\{\{")
_DIRECTLY_RENDERED_SOURCES: ContextVar[tuple[Path, set[str]] | None] = ContextVar(
    "sprout_directly_rendered_sources",
    default=None,
)
_BINARY_PREFIXES = (
    b"\x1f\x8b",
    b"PK\x03\x04",
    b"\x89PNG\r\n\x1a\n",
    b"%PDF-",
    b"\x7fELF",
)
_DOUBLE_BRACE_FILENAMES = frozenset(
    {
        "Justfile",
        "justfile",
        ".goreleaser.yaml",
        ".goreleaser.yml",
    }
)
_DOUBLE_BRACE_SUFFIXES = frozenset({".just", ".gotmpl", ".tmpl"})
_SAFETY_DISABLED_KEYS = frozenset({"create_github_repo", "git_init"})
_FALLBACK_TEXT_CANDIDATES = (
    "Example project description",
    "example-project",
    "example_project",
    "ExampleProject",
    "com.example.project",
    "1.0.0",
    "example@example.com",
    "https://example.com/owner/example-project",
)
_LARGE_CHOICE_THRESHOLD = 8
_PROBE_DESTINATION = Path("example-project")
_NON_GITHUB_URL = "https://gitlab.com/example/example-project"


class IssuePayload(TypedDict, total=False):
    code: str
    message: str
    path: str
    scenario: str


class ValidationPayload(TypedDict):
    covered_files: int
    issues: list[IssuePayload]
    ok: bool
    scenarios_run: int
    template: str
    template_files: int


@dataclass(frozen=True)
class TemplateValidationIssue:
    code: str
    message: str
    path: str | None = None
    scenario: str | None = None

    def to_dict(self) -> IssuePayload:
        payload: IssuePayload = {
            "code": self.code,
            "message": self.message,
        }
        if self.path is not None:
            payload["path"] = self.path

        if self.scenario is not None:
            payload["scenario"] = self.scenario

        return payload


@dataclass(frozen=True)
class TemplateValidationResult:
    covered_files: int
    issues: tuple[TemplateValidationIssue, ...]
    scenarios_run: int
    template: str
    template_files: int

    @property
    def ok(self) -> bool:
        return not self.issues

    def to_dict(self) -> ValidationPayload:
        return {
            "covered_files": self.covered_files,
            "issues": [issue.to_dict() for issue in self.issues],
            "ok": self.ok,
            "scenarios_run": self.scenarios_run,
            "template": self.template,
            "template_files": self.template_files,
        }


@dataclass(frozen=True)
class ValidationScenario:
    answers: dict[str, DefaultValue]
    name: str


def validate_template(
    template: str | Path = ".",
    *,
    strict_coverage: bool = True,
) -> TemplateValidationResult:
    """
    Validate a Sprout manifest, template syntax, generated scenarios, and file coverage.

    Args:
        template (str | Path): Local path, Git URL, or owner/repo shorthand.
        strict_coverage (bool): Report template files never rendered by any generated scenario.
    """
    template_label = str(template)
    issues: list[TemplateValidationIssue] = []
    source: TemplateSource | None = None
    try:
        source = TemplateSource.from_source(template_label)
        return _validate_loaded_root(
            source.root,
            template_label=template_label,
            strict_coverage=strict_coverage,
        )
    except SproutError as error:
        issues.append(TemplateValidationIssue(code="manifest", message=error.message))
    except Exception as error:  # noqa: BLE001 - report unexpected manifest errors cleanly.
        issues.append(TemplateValidationIssue(code="manifest", message=str(error)))
    finally:
        if source is not None:
            source.close()

    return TemplateValidationResult(
        covered_files=0,
        issues=tuple(issues),
        scenarios_run=0,
        template=template_label,
        template_files=0,
    )


def _validate_loaded_root(
    root: Path,
    *,
    template_label: str,
    strict_coverage: bool,
) -> TemplateValidationResult:
    issues: list[TemplateValidationIssue] = []
    manifest = load_manifest(root)
    with manifest.imports.activate() if manifest.imports is not None else nullcontext():
        template_dir = resolve_template_directory(root, manifest.template_dir)
        if not template_dir.is_dir():
            issues.append(
                TemplateValidationIssue(
                    code="manifest",
                    message=f"Template directory does not exist: {template_dir}.",
                )
            )

            return TemplateValidationResult(
                covered_files=0,
                issues=tuple(issues),
                scenarios_run=0,
                template=template_label,
                template_files=0,
            )

        template_files = list_template_files(template_dir)
        all_relative = {path.relative_to(template_dir).as_posix() for path in template_files}

        if not template_files:
            issues.append(
                TemplateValidationIssue(
                    code="manifest",
                    message=f"Template directory contains no files: {template_dir}.",
                )
            )

            return TemplateValidationResult(
                covered_files=0,
                issues=tuple(issues),
                scenarios_run=0,
                template=template_label,
                template_files=0,
            )

        env = _build_validation_environment(template_dir, manifest)
        _check_static_jinja_syntax(env, template_dir, template_files, issues)

        questions = _load_and_check_questions(manifest, env, root, template_dir, issues)
        if questions is None:
            return TemplateValidationResult(
                covered_files=0,
                issues=tuple(issues),
                scenarios_run=0,
                template=template_label,
                template_files=len(all_relative),
            )

        scenarios = _build_scenarios(questions, issues)
        question_keys = frozenset(question.key for question in questions)
        covered_sources: set[str] = set()
        _run_scenarios(
            manifest=manifest,
            root=root,
            template_dir=template_dir,
            scenarios=scenarios,
            question_keys=question_keys,
            covered_sources=covered_sources,
            issues=issues,
        )

        if strict_coverage:
            issues.extend(
                TemplateValidationIssue(
                    code="coverage",
                    message="Template file was not rendered in any validation scenario.",
                    path=uncovered,
                )
                for uncovered in sorted(all_relative - covered_sources)
            )

    return TemplateValidationResult(
        covered_files=len(covered_sources & all_relative),
        issues=tuple(issues),
        scenarios_run=len(scenarios),
        template=template_label,
        template_files=len(all_relative),
    )


class ValidationTemplate(Template):
    """Record template source paths when direct Jinja renders succeed."""

    def render(self, *args: object, **kwargs: object) -> str:
        result = super().render(*args, **kwargs)
        tracking = _DIRECTLY_RENDERED_SOURCES.get()
        if tracking is not None:
            template_dir, recorded = tracking
            source_relative = _resolve_template_source_name(self, template_dir)
            if source_relative is not None:
                recorded.add(source_relative)

        return result


def _resolve_template_source_name(template: Template, template_dir: Path) -> str | None:
    if template.filename is not None:
        try:
            return Path(template.filename).resolve().relative_to(template_dir).as_posix()
        except (OSError, ValueError):
            pass

    return template.name


@contextmanager
def _track_direct_renders(template_dir: Path) -> Generator[set[str]]:
    recorded: set[str] = set()
    token = _DIRECTLY_RENDERED_SOURCES.set((template_dir.resolve(), recorded))
    try:
        yield recorded
    finally:
        _DIRECTLY_RENDERED_SOURCES.reset(token)


def _build_validation_environment(template_dir: Path, manifest: Manifest) -> Environment:
    env = build_environment(template_dir, extensions=manifest.extensions or ())
    env.undefined = StrictUndefined
    env.template_class = ValidationTemplate

    return env


def _check_static_jinja_syntax(
    env: Environment,
    template_dir: Path,
    template_files: Sequence[Path],
    issues: list[TemplateValidationIssue],
) -> None:
    for source in template_files:
        relative = source.relative_to(template_dir).as_posix()
        if "{{" in relative or "{%" in relative:
            try:
                env.parse(relative)
            except TemplateError as error:
                issues.append(
                    TemplateValidationIssue(
                        code="jinja_syntax",
                        message=f"Invalid Jinja syntax in path: {error}",
                        path=relative,
                    )
                )

        if source.suffix != ".jinja":
            continue

        try:
            text = source.read_text(encoding="utf-8")
            env.parse(text)
        except UnicodeDecodeError as error:
            issues.append(
                TemplateValidationIssue(
                    code="jinja_syntax",
                    message=f"Template file is not valid UTF-8: {error}",
                    path=relative,
                )
            )
        except TemplateError as error:
            issues.append(
                TemplateValidationIssue(
                    code="jinja_syntax",
                    message=str(error),
                    path=relative,
                )
            )


def _load_and_check_questions(
    manifest: Manifest,
    env: Environment,
    root: Path,
    template_dir: Path,
    issues: list[TemplateValidationIssue],
) -> Sequence[Question] | None:
    try:
        questions = resolve_questions(manifest.questions, env, _PROBE_DESTINATION)
    except Exception as error:  # noqa: BLE001 - report manifest errors cleanly.
        issues.append(
            TemplateValidationIssue(
                code="question",
                message=f"Failed to resolve questions: {error}",
            )
        )

        return None

    seen_keys: set[str] = set()
    for question in questions:
        if question.key in seen_keys:
            issues.append(
                TemplateValidationIssue(
                    code="question",
                    message=f"Duplicate question key: {question.key!r}.",
                )
            )

        seen_keys.add(question.key)

    try:
        question_cli_destinations(questions, cli_boolean_style=manifest.cli_boolean_style)
    except SproutError as error:
        issues.append(TemplateValidationIssue(code="question", message=error.message))

    try:
        title_context = ManifestContext(
            env=env,
            template_dir=template_dir,
            template_root=root,
            destination=_PROBE_DESTINATION,
            answers={},
            style=manifest.style or CompactStyle(),
        )
        resolve_title(manifest.title, context=title_context)
    except Exception as error:  # noqa: BLE001 - report title hook failures cleanly.
        issues.append(
            TemplateValidationIssue(
                code="manifest",
                message=f"Failed to resolve title: {error}",
            )
        )

    return questions


def _is_yes_no_question(question: Question, answers: Mapping[str, DefaultValue]) -> bool:
    choices = question.resolve_choices(answers)

    return question.parser is parse_yes_no and list(choices or ()) == list(YES_NO_CHOICES)


def _safety_overrides(questions: Sequence[Question]) -> dict[str, DefaultValue]:
    overrides: dict[str, DefaultValue] = {}
    for question in questions:
        if question.key in _SAFETY_DISABLED_KEYS and question.parser is parse_yes_no:
            overrides[question.key] = "no"

    return overrides


def _process_value(
    question: Question,
    answers: Mapping[str, DefaultValue],
    value: DefaultValue,
    *,
    from_override: bool,
) -> DefaultValue:
    processor = AnswerProcessor(question, answers)
    if from_override:
        return processor.process_cli(value)

    if question.multiselect:
        items = list(value) if isinstance(value, (list, tuple, set)) else []
        return processor.process_cli(items)

    choices = question.resolve_choices(answers)
    if choices:
        return processor.process_cli(value)

    raw = "" if value is None else str(value)

    return processor.process(value, raw=raw)


def _repair_question_value(
    question: Question,
    answers: Mapping[str, DefaultValue],
) -> tuple[bool, DefaultValue]:
    processor = AnswerProcessor(question, answers)
    choices = question.resolve_choices(answers)
    if choices:
        if question.multiselect:
            all_values = [choice for choice, _label in choices]
            for candidate in (all_values, []):
                try:
                    return True, processor.process_cli(candidate)
                except ValueError:
                    continue

            return False, None

        ordered = [choice for choice, _label in choices if choice != "None"]
        if any(choice == "None" for choice, _label in choices):
            ordered.append("None")

        for choice in ordered:
            try:
                return True, processor.process_cli(choice)
            except ValueError:
                continue

        return False, None

    for text in _FALLBACK_TEXT_CANDIDATES:
        try:
            return True, processor.process(text, raw=text)
        except ValueError:
            continue

    return False, None


def _resolve_raw_value(
    question: Question,
    answers: Mapping[str, DefaultValue],
    safety: Mapping[str, DefaultValue],
    overrides: Mapping[str, DefaultValue],
    *,
    scenario_name: str,
    issues: list[TemplateValidationIssue],
    report_errors: bool,
) -> tuple[bool, DefaultValue, bool]:
    if question.key in safety:
        return True, safety[question.key], True

    if question.key in overrides:
        return True, overrides[question.key], True

    try:
        return True, question.resolve_default(answers), False
    except Exception as error:  # noqa: BLE001 - report default factory failures cleanly.
        if report_errors:
            issues.append(
                TemplateValidationIssue(
                    code="question",
                    message=f"Question {question.key!r} default failed: {error}",
                    scenario=scenario_name,
                )
            )

        return False, None, False


def _resolve_question_answer(
    question: Question,
    answers: Mapping[str, DefaultValue],
    safety: Mapping[str, DefaultValue],
    overrides: Mapping[str, DefaultValue],
    *,
    scenario_name: str,
    allow_repair: bool,
    issues: list[TemplateValidationIssue],
    report_errors: bool,
) -> tuple[bool, DefaultValue]:
    resolved_ok, raw_value, from_override = _resolve_raw_value(
        question,
        answers,
        safety,
        overrides,
        scenario_name=scenario_name,
        issues=issues,
        report_errors=report_errors,
    )
    if not resolved_ok:
        return False, None

    if raw_value is None and not from_override:
        repaired, repaired_value = _repair_question_value(question, answers)
        if repaired:
            return True, repaired_value

        if report_errors:
            issues.append(
                TemplateValidationIssue(
                    code="question",
                    message=f"Question {question.key!r} has no default and no valid sample value.",
                    scenario=scenario_name,
                )
            )

        return False, None

    try:
        processed = _process_value(question, answers, raw_value, from_override=from_override)
    except Exception as error:  # noqa: BLE001 - report validator/parser failures cleanly.
        if allow_repair and not from_override:
            repaired, repaired_value = _repair_question_value(question, answers)
            if repaired:
                return True, repaired_value

        if report_errors:
            issues.append(
                TemplateValidationIssue(
                    code="question",
                    message=f"Question {question.key!r} failed validation: {error}",
                    scenario=scenario_name,
                )
            )

        return False, None

    return True, processed


def _resolve_scenario_answers(
    questions: Sequence[Question],
    overrides: Mapping[str, DefaultValue],
    *,
    scenario_name: str,
    allow_repair: bool,
    issues: list[TemplateValidationIssue],
    report_errors: bool,
) -> dict[str, DefaultValue] | None:
    answers: dict[str, DefaultValue] = {}
    safety = _safety_overrides(questions)

    for question in questions:
        try:
            should_ask = question.should_ask(answers)
        except Exception as error:  # noqa: BLE001 - report dynamic when() failures cleanly.
            if report_errors:
                issues.append(
                    TemplateValidationIssue(
                        code="question",
                        message=f"Question {question.key!r} condition failed: {error}",
                        scenario=scenario_name,
                    )
                )

            return None

        if not should_ask:
            continue

        resolved_ok, value = _resolve_question_answer(
            question,
            answers,
            safety,
            overrides,
            scenario_name=scenario_name,
            allow_repair=allow_repair,
            issues=issues,
            report_errors=report_errors,
        )
        if not resolved_ok:
            return None

        answers[question.key] = value

    return answers


def _select_representative_choices(choices: Sequence[tuple[str, str]]) -> list[str]:
    values = [value for value, _label in choices]
    if len(values) <= _LARGE_CHOICE_THRESHOLD:
        return values

    selected: list[str] = []
    if "None" in values:
        selected.append("None")

    non_none = [value for value in values if value != "None"]
    selected.extend(non_none[:2])
    if "NCSA" in values and "NCSA" not in selected:
        selected.append("NCSA")

    return selected


def _scenario_signature(answers: Mapping[str, DefaultValue]) -> str:
    return json.dumps(
        {
            key: str(value) if not isinstance(value, (bool, int, float, str, list)) else value
            for key, value in sorted(answers.items())
        },
        sort_keys=True,
    )


def _add_scenario(
    scenarios: list[ValidationScenario],
    seen: set[str],
    name: str,
    answers: dict[str, DefaultValue] | None,
) -> None:
    if answers is None:
        return

    signature = _scenario_signature(answers)
    if signature in seen:
        return

    seen.add(signature)
    scenarios.append(ValidationScenario(answers=answers, name=name))


def _feature_override_map(
    questions: Sequence[Question],
    baseline: Mapping[str, DefaultValue],
    *,
    enable: bool,
) -> dict[str, DefaultValue]:
    overrides: dict[str, DefaultValue] = {}
    probe: dict[str, DefaultValue] = dict(baseline)

    for question in questions:
        if question.key in _SAFETY_DISABLED_KEYS:
            continue

        if _is_yes_no_question(question, probe):
            overrides[question.key] = "yes" if enable else "no"
            probe[question.key] = enable
            continue

        choices = question.resolve_choices(probe)
        if not choices:
            continue

        if question.multiselect:
            selected = [choice for choice, _label in choices] if enable else []
            overrides[question.key] = selected
            probe[question.key] = selected
            continue

        values = [choice for choice, _label in choices]
        if "None" in values:
            if enable:
                first_non_none = next((value for value in values if value != "None"), None)
                if first_non_none is not None:
                    overrides[question.key] = first_non_none
                    probe[question.key] = first_non_none
            else:
                overrides[question.key] = "None"
                probe[question.key] = "None"

    return overrides


def _add_question_scenarios(
    question: Question,
    *,
    questions: Sequence[Question],
    baseline: Mapping[str, DefaultValue],
    all_enabled_overrides: Mapping[str, DefaultValue],
    scenarios: list[ValidationScenario],
    seen: set[str],
    issues: list[TemplateValidationIssue],
) -> None:
    if question.key in _SAFETY_DISABLED_KEYS:
        return

    choices = question.resolve_choices(baseline)

    if _is_yes_no_question(question, baseline):
        current = bool(baseline.get(question.key))
        flipped = "no" if current else "yes"
        resolved = _resolve_scenario_answers(
            questions,
            {question.key: flipped},
            scenario_name=f"{question.key}={flipped}",
            allow_repair=True,
            issues=issues,
            report_errors=False,
        )
        _add_scenario(scenarios, seen, f"{question.key}={flipped}", resolved)

        return

    if not choices:
        return

    if question.multiselect:
        for label, values in (
            (f"{question.key}=none", []),
            (f"{question.key}=all", [choice for choice, _label in choices]),
        ):
            resolved = _resolve_scenario_answers(
                questions,
                {question.key: values},
                scenario_name=label,
                allow_repair=True,
                issues=issues,
                report_errors=False,
            )
            _add_scenario(scenarios, seen, label, resolved)

        return

    for choice in _select_representative_choices(choices):
        resolved = _resolve_scenario_answers(
            questions,
            {question.key: choice},
            scenario_name=f"{question.key}={choice}",
            allow_repair=True,
            issues=issues,
            report_errors=False,
        )
        _add_scenario(scenarios, seen, f"{question.key}={choice}", resolved)

        if len(choices) <= _LARGE_CHOICE_THRESHOLD:
            combined = {**all_enabled_overrides, question.key: choice}
            resolved_enabled = _resolve_scenario_answers(
                questions,
                combined,
                scenario_name=f"all-enabled,{question.key}={choice}",
                allow_repair=True,
                issues=issues,
                report_errors=False,
            )
            _add_scenario(
                scenarios,
                seen,
                f"all-enabled,{question.key}={choice}",
                resolved_enabled,
            )


def _build_scenarios(
    questions: Sequence[Question],
    issues: list[TemplateValidationIssue],
) -> list[ValidationScenario]:
    scenarios: list[ValidationScenario] = []
    seen: set[str] = set()

    baseline = _resolve_scenario_answers(
        questions,
        {},
        scenario_name="defaults",
        allow_repair=False,
        issues=issues,
        report_errors=True,
    )
    if baseline is None:
        return scenarios

    _add_scenario(scenarios, seen, "defaults", baseline)

    all_enabled_overrides = _feature_override_map(questions, baseline, enable=True)
    minimal_overrides = _feature_override_map(questions, baseline, enable=False)
    for label, overrides in (
        ("all-enabled", all_enabled_overrides),
        ("minimal", minimal_overrides),
    ):
        resolved = _resolve_scenario_answers(
            questions,
            overrides,
            scenario_name=label,
            allow_repair=True,
            issues=issues,
            report_errors=False,
        )
        _add_scenario(scenarios, seen, label, resolved)

    for question in questions:
        _add_question_scenarios(
            question,
            questions=questions,
            baseline=baseline,
            all_enabled_overrides=all_enabled_overrides,
            scenarios=scenarios,
            seen=seen,
            issues=issues,
        )

    repo_url = baseline.get("repository_url")
    if isinstance(repo_url, str) and is_github_repository_url(repo_url):
        non_github = _resolve_scenario_answers(
            questions,
            {"repository_url": _NON_GITHUB_URL},
            scenario_name="repository_url=non-github",
            allow_repair=True,
            issues=issues,
            report_errors=False,
        )
        _add_scenario(scenarios, seen, "repository_url=non-github", non_github)

    return scenarios


def _run_scenarios(
    *,
    manifest: Manifest,
    root: Path,
    template_dir: Path,
    scenarios: Sequence[ValidationScenario],
    question_keys: frozenset[str],
    covered_sources: set[str],
    issues: list[TemplateValidationIssue],
) -> None:
    if not scenarios:
        return

    with tempfile.TemporaryDirectory(prefix="sprout-validate-") as directory:
        temp_root = Path(directory)
        for index, scenario in enumerate(scenarios):
            destination = temp_root / f"scenario-{index}"
            destination.mkdir(parents=True, exist_ok=True)
            env = _build_validation_environment(template_dir, manifest)
            try:
                with (
                    track_rendered_sources() as rendered,
                    _track_direct_renders(template_dir) as directly_rendered,
                ):
                    _render_scenario(
                        manifest=manifest,
                        env=env,
                        root=root,
                        template_dir=template_dir,
                        destination=destination,
                        answers=scenario.answers,
                    )
                    covered_sources.update(rendered.values())
                    covered_sources.update(directly_rendered)
            except Exception as error:  # noqa: BLE001 - report render errors cleanly.
                issues.append(
                    TemplateValidationIssue(
                        code="render",
                        message=str(error),
                        scenario=scenario.name,
                    )
                )
                continue

            _validate_rendered_output(
                destination,
                rendered_sources=rendered,
                question_keys=question_keys,
                scenario_name=scenario.name,
                issues=issues,
            )


def _render_scenario(
    *,
    manifest: Manifest,
    env: Environment,
    root: Path,
    template_dir: Path,
    destination: Path,
    answers: Mapping[str, DefaultValue],
) -> None:
    scenario_answers = dict(answers)
    if manifest.apply is not None:
        context = ManifestContext(
            env=env,
            template_dir=template_dir,
            template_root=root,
            destination=destination,
            answers=scenario_answers,
            style=manifest.style or CompactStyle(),
        )
        manifest.apply(context)

        return

    render_templates(
        env,
        template_dir,
        destination,
        scenario_answers,
        skip=manifest.skip,
        render_paths=True,
    )


def _is_binary_bytes(raw: bytes) -> bool:
    return b"\x00" in raw or any(raw.startswith(prefix) for prefix in _BINARY_PREFIXES)


def _is_workflow_file(relative_posix: str) -> bool:
    return relative_posix.startswith(".github/workflows/") and relative_posix.endswith(
        (".yml", ".yaml")
    )


def _allows_double_braces(path: Path) -> bool:
    return path.name in _DOUBLE_BRACE_FILENAMES or path.suffix in _DOUBLE_BRACE_SUFFIXES


def _validate_rendered_output(
    destination: Path,
    *,
    rendered_sources: Mapping[str, str],
    question_keys: frozenset[str],
    scenario_name: str,
    issues: list[TemplateValidationIssue],
) -> None:
    for path in sorted(destination.rglob("*")):
        if not path.is_file():
            continue

        relative = path.relative_to(destination).as_posix()
        if path.suffix == ".jinja":
            issues.append(
                TemplateValidationIssue(
                    code="unrendered_marker",
                    message="Generated file still has a .jinja suffix.",
                    path=relative,
                    scenario=scenario_name,
                )
            )

        raw = path.read_bytes()
        if _is_binary_bytes(raw):
            continue

        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue

        source_relative = rendered_sources.get(relative)
        from_jinja = source_relative is None or source_relative.endswith(".jinja")
        if from_jinja:
            _check_unrendered_markers(path, relative, text, scenario_name, issues)
        else:
            _check_static_file_markers(path, relative, text, question_keys, scenario_name, issues)

        _check_config_syntax(path, relative, text, scenario_name, issues)


def _check_static_file_markers(
    path: Path,
    relative: str,
    text: str,
    question_keys: frozenset[str],
    scenario_name: str,
    issues: list[TemplateValidationIssue],
) -> None:
    if not question_keys or ("{{" not in text and "{%" not in text):
        return

    keys_pattern = "|".join(re.escape(key) for key in sorted(question_keys, key=len, reverse=True))
    starter = r"\{%" if _allows_double_braces(path) else r"(?<!\$)\{\{|\{%"
    match = re.search(rf"({starter})[^}}]*\b({keys_pattern})\b", text)
    if match:
        issues.append(
            TemplateValidationIssue(
                code="unrendered_marker",
                message=(
                    f"Static file references question key {match.group(2)!r} inside Jinja syntax "
                    "(missing .jinja suffix?)."
                ),
                path=relative,
                scenario=scenario_name,
            )
        )


def _check_unrendered_markers(
    path: Path,
    relative: str,
    text: str,
    scenario_name: str,
    issues: list[TemplateValidationIssue],
) -> None:
    if "{%" in text:
        issues.append(
            TemplateValidationIssue(
                code="unrendered_marker",
                message="Unrendered Jinja statement marker '{%' found.",
                path=relative,
                scenario=scenario_name,
            )
        )

    if _UNRENDERED_COMMENT_PATTERN.search(text):
        issues.append(
            TemplateValidationIssue(
                code="unrendered_marker",
                message="Unrendered Jinja comment marker '{#' found.",
                path=relative,
                scenario=scenario_name,
            )
        )

    if not _allows_double_braces(path) and _UNRENDERED_EXPR_PATTERN.search(text):
        message = (
            "Unrendered Jinja expression marker '{{' found in workflow."
            if _is_workflow_file(relative)
            else "Unrendered Jinja expression marker '{{' found."
        )
        issues.append(
            TemplateValidationIssue(
                code="unrendered_marker",
                message=message,
                path=relative,
                scenario=scenario_name,
            )
        )


def _check_config_syntax(
    path: Path,
    relative: str,
    text: str,
    scenario_name: str,
    issues: list[TemplateValidationIssue],
) -> None:
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            json.loads(text)
        except (json.JSONDecodeError, ValueError, RecursionError) as error:
            issues.append(
                TemplateValidationIssue(
                    code="config_syntax",
                    message=f"Invalid JSON: {error}",
                    path=relative,
                    scenario=scenario_name,
                )
            )

        return

    if suffix == ".toml":
        try:
            tomllib.loads(text)
        except (tomllib.TOMLDecodeError, ValueError, RecursionError) as error:
            issues.append(
                TemplateValidationIssue(
                    code="config_syntax",
                    message=f"Invalid TOML: {error}",
                    path=relative,
                    scenario=scenario_name,
                )
            )

        return

    if suffix in {".yml", ".yaml"}:
        try:
            for _document in yaml.safe_load_all(text):
                pass
        except (yaml.YAMLError, ValueError, RecursionError) as error:
            issues.append(
                TemplateValidationIssue(
                    code="config_syntax",
                    message=f"Invalid YAML: {error}",
                    path=relative,
                    scenario=scenario_name,
                )
            )


__all__ = [
    "IssuePayload",
    "TemplateValidationIssue",
    "TemplateValidationResult",
    "ValidationPayload",
    "validate_template",
]
