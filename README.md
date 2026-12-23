<h1 align="center">Sprout</h1>

<p align="center">
  Sprout is a Jinja2-based project generator with a Python manifest.
</p>

<p align="center">
  <a href="https://github.com/zigai/sprout/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/zigai/sprout/tests.yml?branch=master&label=tests&labelColor=30363d" alt="tests"></a>
  <a href="https://pypi.org/project/sprout-template/"><img src="https://img.shields.io/pypi/v/sprout-template?label=PyPI&color=blue&logo=pypi&logoColor=white&labelColor=30363d" alt="PyPI"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.12+-blue?logo=python&logoColor=white&labelColor=30363d" alt="Python"></a>
  <a href="https://pepy.tech/projects/sprout-template"><img src="https://img.shields.io/pypi/dm/sprout-template?label=downloads&color=blue&labelColor=30363d" alt="downloads"></a>
  <a href="https://pepy.tech/projects/sprout-template"><img src="https://img.shields.io/pepy/dt/sprout-template?label=downloads&color=blue&labelColor=30363d" alt="downloads"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/zigai/sprout?label=license&labelColor=30363d" alt="license"></a>
</p>

![Sprout generating a Python project interactively](assets/demo.avif)

Instead of configuring prompts in YAML, define `questions` in `sprout.py`:

```python
from sprout import Question

questions = [
    Question(key="project_name", prompt="Project name"),
]
```

- One `sprout.py` drives interactive prompts, CLI flags, validation, and conditional flow.
- Files in `template/` are rendered if they end in `.jinja`, otherwise copied as-is.
- Load templates from local paths, Git URLs, `owner/repo` shorthand, subdirectories, or saved aliases.

## Install

```bash
uv tool install sprout-template
```

Or run without installing:

```bash
uvx --from sprout-template sprout <command>
```

## Commands

```text
$ sprout --help
Usage: sprout [--help] {init,add,new,list,validate}

Create projects from Sprout templates.

Options:
  --help    Show this help message and exit

Commands:
  init      Create a minimal Sprout template scaffold.
  add       Add a source to the trusted template registry.
  new       Generate a project from a template.
  list      List trusted templates.
  validate  Validate a Sprout template manifest and rendered output.
```

## Documentation

- [CLI reference](docs/cli.md)
  - [Commands](docs/cli.md#commands)
  - [Template sources](docs/cli.md#template-sources)
  - [Initialize a template](docs/cli.md#initialize-a-template)
  - [Trusted templates](docs/cli.md#trusted-templates)
  - [Validate a template](docs/cli.md#validate-a-template)
- [Questions and CLI flags](docs/questions.md)
  - [Question model](docs/questions.md#question-model)
  - [Choices](docs/questions.md#choices)
  - [Multiselect](docs/questions.md#multiselect)
  - [Booleans](docs/questions.md#booleans)
  - [Conditional flow](docs/questions.md#conditional-flow)
  - [Defaults, parsers, and validators](docs/questions.md#defaults-parsers-and-validators)
  - [Destination-aware questions](docs/questions.md#destination-aware-questions)
  - [Built-in question builders](docs/questions.md#built-in-question-builders)
- [Writing templates](docs/templates.md)
  - [Template structure](docs/templates.md#template-structure)
  - [Rendering and skipping files](docs/templates.md#rendering-and-skipping-files)
  - [Jinja environment](docs/templates.md#jinja-environment)
  - [Prompt title and style](docs/templates.md#prompt-title-and-style)
  - [Project rendering and post-actions](docs/templates.md#project-rendering-and-post-actions)
  - [Custom generation](docs/templates.md#custom-generation)
  - [Error handling](docs/templates.md#error-handling)

## License

[MIT](LICENSE)
