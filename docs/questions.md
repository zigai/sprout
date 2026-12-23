# Questions and CLI Flags

## Contents

- [Question model](#question-model)
- [Choices](#choices)
- [Multiselect](#multiselect)
- [Booleans](#booleans)
- [Conditional flow](#conditional-flow)
- [Defaults, parsers, and validators](#defaults-parsers-and-validators)
- [Destination-aware questions](#destination-aware-questions)
- [Built-in question builders](#built-in-question-builders)

## Question model

Each `Question` describes one prompt and its corresponding CLI flag:

```python
from sprout import Question

Question(
    key="project_name",
    prompt="Project name",
    help="Used for package metadata and generated paths",
    default="demo",
    metavar="name",
)
```

`key` is the answer dictionary key and becomes the CLI flag name:

```text
project_name -> --project-name
```

## Choices

Use `choices` when the answer should come from a closed list:

```python
from sprout import Question

questions = [
    Question(
        key="package_manager",
        prompt="Package manager",
        choices=[("uv", "uv"), ("pip", "pip")],
        default="uv",
    ),
]
```

## Multiselect

```python
from sprout import Question

questions = [
    Question(
        key="workflow",
        prompt="Workflows",
        choices=[("tests", "Tests"), ("lint", "Lint")],
        multiselect=True,
    ),
]
```

From the CLI:

```bash
sprout new <template-path> <project-path> --workflow tests --workflow lint
```

## Booleans

Use `Question.yes_no`:

```python
from sprout import Question

questions = [
    Question.yes_no(
        key="git_init",
        prompt="Initialize Git?",
        default=True,
    ),
]
```

By default, yes/no questions become paired boolean CLI flags:

```bash
sprout new <template-path> <project-path> --git-init
sprout new <template-path> <project-path> --no-git-init
```

In `--help`, paired flags appear with bracket negation: `--[no-]git-init`.

To accept explicit `yes`/`no` values instead, set `cli_boolean_style` in `sprout.py`:

```python
cli_boolean_style = "yes-no"
```

```bash
sprout new <template-path> <project-path> --git-init yes
sprout new <template-path> <project-path> --git-init no
```

## Conditional flow

`when` can be a boolean or a callable receiving the answers collected so far:

```python
from sprout import Question

questions = [
    Question.yes_no(
        key="create_github_repo",
        prompt="Create GitHub repository?",
        default=False,
    ),
    Question(
        key="github_repo_visibility",
        prompt="GitHub repository visibility",
        choices=[("private", "Private"), ("public", "Public")],
        default="private",
        when=lambda answers: bool(answers.get("create_github_repo")),
    ),
]
```

## Defaults, parsers, and validators

Defaults can be static values or callables. Use `default=""` for a text prompt that accepts a blank answer.

```python
from sprout import Question

questions = [
    Question(
        key="package_name",
        prompt="Package name",
        default=lambda answers: str(answers["project_name"]).replace("-", "_"),
    ),
]
```

Validators return `(valid, message)`:

```python
from sprout import Question, validate_repository_url

questions = [
    Question(
        key="repository_url",
        prompt="Repository URL",
        validators=[validate_repository_url],
    ),
]
```

Built-in validators include `validate_repository_url`, `validate_github_repository_url`, `validate_repository_name`, `validate_npm_package_name`, and `validate_semver`.

## Destination-aware questions

When question definitions depend on runtime context, define `questions` as a callable accepting `env` and `destination`:

```python
from pathlib import Path
from jinja2 import Environment
from sprout import Question


def questions(env: Environment, destination: Path) -> list[Question]:
    return [
        Question(
            key="project_name",
            prompt="Project name",
            default=destination.name,
        ),
    ]
```

## Built-in question builders

Sprout ships reusable builders for common project prompts:

- `author_questions(env, allow_empty=False)`
- `description_question(prompt=..., validators=...)`
- `repository_url_question(env, ...)`
- `git_questions(default_create_github_repo=False, default_visibility="private", ...)`
- `license_question(choices=..., default=NO_LICENSE)`
- `workflow_question(choices, key="github_actions", ...)`
