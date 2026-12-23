# Writing Templates

## Contents

- [Template structure](#template-structure)
- [Rendering and skipping files](#rendering-and-skipping-files)
- [Jinja environment](#jinja-environment)
- [Prompt title and style](#prompt-title-and-style)
- [Project rendering and post-actions](#project-rendering-and-post-actions)
- [Custom generation](#custom-generation)
- [Error handling](#error-handling)

## Template structure

A template root (the repository or its subdirectory) must contain `sprout.py`. The only required export is `questions`:

```python
from sprout import Question

questions = [
    Question(key="project_name", prompt="Project name"),
]
```

Optional exports: `template_dir`, `style`, `extensions`, `title`, `cli_boolean_style`, `should_skip_file(relative_path, answers)`, and `apply(context)`.

## Rendering and skipping files

Default rendering reads from `template_dir`, or `template` when omitted:

```python
template_dir = "template"
```

Files ending in `.jinja` are rendered with Jinja2 and written without the `.jinja` suffix. Other files are copied as-is.

Define `should_skip_file` to omit files based on collected answers:

```python
from sprout import NO_LICENSE


def should_skip_file(relative_path: str, answers: dict[str, object]) -> bool:
    return relative_path == "LICENSE.jinja" and answers.get("license") == NO_LICENSE
```

Use `should_skip_license_file` and `skip_workflows` for standard license and workflow filtering.

## Jinja environment

Register Jinja2 extension classes with `extensions`:

```python
from sprout import CurrentYearExtension, GitDefaultsExtension, LicenseExtension

extensions = [GitDefaultsExtension, CurrentYearExtension, LicenseExtension]
```

When `extensions` is omitted, Sprout enables `GitDefaultsExtension`, exposing:

- `default_branch`
- `git_user_name`
- `git_user_email`
- `github_username`

Include `GitDefaultsExtension` explicitly when defining a custom `extensions` list if you still need those globals.

- `CurrentYearExtension` exposes `current_year`.
- `LicenseExtension` exposes bundled SPDX license text rendering helpers.

## Prompt title and style

Set `title` as a string or a callable receiving `ManifestContext`:

```python
title = "Generate a Python package"
```

```python
from sprout import ManifestContext


def title(context: ManifestContext) -> str | None:
    return f"Generate project in {context.destination}"
```

Assign `style` to a `sprout.CompactStyle` (default) or `sprout.RailStyle` instance to customize prompt layout and colors.

## Project rendering and post-actions

Use `render_project` inside `apply(context)` to render files and run optional Git initialization, initial commit, and GitHub repository creation steps with live step progress:

```python
from sprout import ManifestContext, ProjectPostActionOptions, render_project


def apply(context: ManifestContext):
    return render_project(
        context,
        skip=should_skip_file,
        post_actions=ProjectPostActionOptions(fallback_repo_name="my-project"),
    )
```

`ProjectPostActions` also exposes standalone helpers (`ensure_git_repo`, `create_initial_commit`, `create_github_repo`, `run_git_post_actions`) along with identifier (`snake_case`, `kebab_case`, `pascal_case`, `title_case`) and GitHub URL helpers.

## Custom generation

Define `apply(context)` when generation needs custom file creation or post-processing:

```python
from sprout import ManifestContext, render_templates


def apply(context: ManifestContext):
    return render_templates(
        context.env,
        context.template_dir,
        context.destination,
        context.answers,
        render_paths=True,
    )
```

`apply` must accept a single `context` parameter and return `None`, one path, or a sequence of created paths.

## Error handling

Programmatic APIs raise `SproutError` subclasses (`SproutManifestError`, `SproutPromptError`, `SproutGenerationError`, `SproutTemplateSourceError`, `SproutRegistryError`, `SproutScaffoldError`) for expected operational failures. The `sprout` CLI translates these into concise exit messages.
