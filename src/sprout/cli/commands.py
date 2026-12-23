from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.text import Text

from sprout.cli.parser import (
    PreparedTemplate,
    question_cli_destinations,
    resolve_registered_template,
)
from sprout.display import shorten_home
from sprout.errors import SproutGenerationError, SproutScaffoldError
from sprout.execution import execute_manifest, normalize_created_paths, summarize
from sprout.manifest_loader import load_manifest
from sprout.prompt.question import DefaultValue, Question
from sprout.prompt.session import ask_question
from sprout.prompt.style import CompactStyle
from sprout.prompt.terminal import console, supports_live_interaction
from sprout.registry import (
    TemplateRegistry,
    TrustedTemplate,
    derive_template_name,
    normalize_template_name,
    normalize_template_source,
)
from sprout.scaffold import create_template_scaffold
from sprout.template_source import TemplateSource
from sprout.validate import validate_template


@dataclass(frozen=True)
class TemplateCliArgs:
    """
    Hold normalized CLI arguments for template execution.

    Attributes:
        template_src (str): Template source path, Git URL, or owner/repo shorthand.
        destination (Path): Absolute destination directory path.
        force (bool): Whether to allow overwriting in a non-empty destination.
    """

    template_src: str
    destination: Path
    force: bool = False


def generate(
    template: str,
    destination: str | Path,
    *,
    force: bool = False,
) -> int:
    """
    Generate a project from a sprout manifest.

    The manifest can define questions and an optional apply hook.

    Args:
        template: path or git repository containing a sprout.py manifest
        destination: target directory for the generated project
        force: overwrite files in the destination directory if they already exist
    """
    return _run_generate(template, destination, force=force, initial_answers=None, prepared=None)


def init_template(directory: str | Path = ".") -> int:
    """Create a minimal Sprout template scaffold."""
    try:
        root = Path(directory).expanduser().resolve()
    except RuntimeError as e:
        raise SproutScaffoldError(
            f"cannot determine home directory for scaffold directory '{directory}'."
        ) from e

    created = create_template_scaffold(root)
    summarize(normalize_created_paths(created, root), root, noun="template")

    return 0


def add_template(source: str, *, name: str | None = None) -> int:
    """Add a local or remote template source to the trusted registry."""
    normalized_source = normalize_template_source(source)
    default_name = derive_template_name(normalized_source)
    template_name = (
        normalize_template_name(name) if name is not None else _prompt_template_name(default_name)
    )
    registry = TemplateRegistry()
    existing = registry.find(template_name)
    if existing is not None and not _confirm_template_replace(existing, normalized_source):
        raise SystemExit("template registry was not changed.")

    registry.save(TrustedTemplate(name=template_name, source=normalized_source), replacing=existing)
    console.print(
        Text(
            f"Trusted template '{template_name}' now points to {shorten_home(normalized_source)}.",
            style="green",
        )
    )

    return 0


def list_templates() -> int:
    """List trusted template names and their sources."""
    entries = TemplateRegistry().entries()
    if not entries:
        console.print("No trusted templates have been added.")
        return 0

    table = Table(
        box=None,
        collapse_padding=True,
        header_style="",
        pad_edge=False,
        padding=(0, 1),
    )
    table.add_column("Name")
    table.add_column("Source")
    for entry in entries:
        table.add_row(entry.name, shorten_home(entry.source))

    console.print(table)

    return 0


def validate_command(
    template: str | Path = ".",
    *,
    as_json: bool = False,
    strict_coverage: bool = True,
) -> int:
    """Validate a Sprout template manifest, syntax, rendered scenarios, and coverage."""
    resolved = resolve_registered_template(str(template))
    result = validate_template(resolved, strict_coverage=strict_coverage)
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
        return 0 if result.ok else 1

    if result.ok:
        console.print(
            Text(
                f"Validated {shorten_home(resolved)} "
                f"({result.scenarios_run} scenarios, "
                f"{result.covered_files}/{result.template_files} template files covered).",
                style="green",
            )
        )

        return 0

    error_console = Console(stderr=True)
    error_console.print(
        Text(
            f"Validation failed for {shorten_home(resolved)} ({len(result.issues)} issue(s)):",
            style="bold red",
        )
    )
    for issue in result.issues:
        details: list[str] = [f"[{issue.code}]"]
        if issue.scenario:
            details.append(f"({issue.scenario})")

        if issue.path:
            details.append(f"{issue.path}:")

        details.append(issue.message)
        error_console.print(Text(f"  • {' '.join(details)}", style="red"))

    return 1


def _prompt_template_name(default_name: str) -> str:
    if not supports_live_interaction():
        raise SystemExit("--name is required when interactive prompting is unavailable.")

    answer = ask_question(
        Question(key="name", prompt="Template name", default=default_name),
        {},
        CompactStyle(),
    )
    if not isinstance(answer, str):
        raise SystemExit("template name must be text.")

    return normalize_template_name(answer)


def _confirm_template_replace(existing: TrustedTemplate, source: str) -> bool:
    if not supports_live_interaction():
        raise SystemExit(
            f"trusted template '{existing.name}' already exists; interactive confirmation is required."
        )

    answer = ask_question(
        Question.yes_no(
            key="replace",
            prompt=f"Replace trusted template '{existing.name}' with {shorten_home(source)}?",
            default=False,
        ),
        {},
        CompactStyle(),
    )

    return answer is True


def _run_generate(
    template: str,
    destination: str | Path,
    *,
    force: bool,
    initial_answers: dict[str, DefaultValue] | None,
    prepared: PreparedTemplate | None,
) -> int:
    try:
        destination_path = Path(destination).expanduser().resolve()
    except RuntimeError as e:
        raise SproutGenerationError(
            f"cannot determine home directory for destination '{destination}'."
        ) from e

    args = TemplateCliArgs(
        template_src=template,
        destination=destination_path,
        force=force,
    )
    source: TemplateSource | None = None
    try:
        if prepared is not None and prepared.template_src == template:
            template_dir = prepared.template_dir
            manifest = prepared.manifest
        else:
            source = TemplateSource.from_source(args.template_src)
            template_dir = source.root
            manifest = load_manifest(template_dir)

        execute_manifest(
            manifest,
            template_dir=template_dir,
            destination=args.destination,
            force=args.force,
            initial_answers=initial_answers,
        )
    except KeyboardInterrupt:  # pragma: no cover - interactive
        console.print(Text("Aborted by user.", style="bold red"))
        return 1
    finally:
        if source is not None:
            source.close()

    return 0


def _run_init_command(values: Mapping[str, object]) -> int:
    directory = values.get("directory", ".")
    if not isinstance(directory, str):
        raise SystemExit("scaffold directory must be a path.")

    return init_template(directory)


def _run_add_command(values: Mapping[str, object]) -> int:
    source = values.get("source")
    name = values.get("name")

    if not isinstance(source, str):
        raise SystemExit("template source is required.")
    if name is not None and not isinstance(name, str):
        raise SystemExit("template name must be text.")

    return add_template(source, name=name)


def _run_new_command(
    values: Mapping[str, object],
    prepared: PreparedTemplate | None,
) -> int:
    template = values.get("template")
    destination = values.get("destination")
    if not isinstance(template, str) or not isinstance(destination, str):
        raise SystemExit("template and destination are required.")

    cli_answers: dict[str, DefaultValue] = {}
    if prepared is not None:
        destinations = question_cli_destinations(
            prepared.questions,
            cli_boolean_style=prepared.manifest.cli_boolean_style,
        )
        for key, dest in destinations.items():
            if dest in values:
                cli_answers[key] = values[dest]

    return _run_generate(
        prepared.template_src if prepared is not None else resolve_registered_template(template),
        destination,
        force=bool(values.get("force", False)),
        initial_answers=cli_answers or None,
        prepared=prepared,
    )


def _run_validate_command(values: Mapping[str, object]) -> int:
    template = values.get("template", ".")
    if not isinstance(template, str):
        raise SystemExit("template source must be text.")

    return validate_command(
        template,
        as_json=bool(values.get("json", False)),
        strict_coverage=bool(values.get("strict_coverage", True)),
    )


def dispatch_command(
    command: str,
    values: Mapping[str, object],
    prepared: PreparedTemplate | None,
) -> int:
    if command == "init":
        return _run_init_command(values)
    if command == "add":
        return _run_add_command(values)
    if command == "new":
        return _run_new_command(values, prepared)
    if command == "list":
        return list_templates()
    if command == "validate":
        return _run_validate_command(values)

    raise SystemExit(f"unknown command: {command}")


__all__ = [
    "TemplateCliArgs",
    "add_template",
    "dispatch_command",
    "generate",
    "init_template",
    "list_templates",
    "validate_command",
]
